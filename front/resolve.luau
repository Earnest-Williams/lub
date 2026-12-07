local function resolve(tree, source)
    local result = {
        scopes = {}, functions = {}, declarations = {}, references = {},
        declarationByToken = {}, referenceByToken = {}, diagnostics = {},
    }
    local scope, fn
    local captureFloor = 0

    local function enterScope(kind, node)
        local inner = {
            id = #result.scopes + 1, kind = kind, node = node,
            parent = scope, owner = fn, bindings = {value = {}, type = {}, pack = {}},
        }
        result.scopes[inner.id] = inner
        scope = inner
    end

    local function enterFunction(kind, node)
        local inner = {
            id = #result.functions + 1, kind = kind, node = node,
            parent = fn, depth = fn and fn.depth + 1 or 0, upvalues = {}, captures = {},
        }
        result.functions[inner.id] = inner
        fn = inner
    end

    local function spelling(token)
        return token and not token.missing and source:slice(token.first, token.limit) or nil
    end

    local function declare(token, kind, namespace, synthetic, firstWins)
        local name = synthetic or spelling(token)
        if not name then return end
        local binding = {
            id = #result.declarations + 1, kind = kind, namespace = namespace,
            name = name, token = token, scope = scope, owner = fn,
            synthetic = synthetic ~= nil, captured = false,
        }
        result.declarations[binding.id] = binding
        if not synthetic then result.declarationByToken[token] = binding end
        local bindings = scope.bindings[namespace]
        if not firstWins or not bindings[name] then bindings[name] = binding end
    end

    local function reference(token, namespace, qualifier)
        local name = spelling(token)
        if not name then return end
        local binding
        if not qualifier then
            local at = scope
            while at do
                local bindings = at.bindings[namespace]
                binding = bindings and bindings[name]
                if binding then break end
                at = at.parent
            end
        end
        local use = {
            kind = binding and "local" or "global", namespace = namespace, qualifier = qualifier,
            name = name, token = token, declaration = binding, scope = scope, owner = fn,
        }
        result.references[#result.references + 1] = use
        result.referenceByToken[token] = use
        if namespace ~= "value" or not binding then return end
        if binding.owner.depth < captureFloor then
            use.kind = "upvalue"
            use.forbidden = true
            result.diagnostics[#result.diagnostics + 1] = {
                code = "type_function_outer_local", first = token.first, limit = token.limit,
                detail = name, declarationFirst = binding.token.first, declarationLimit = binding.token.limit,
            }
            return
        end
        if binding.owner == fn then return end
        use.kind = "upvalue"
        binding.captured = true
        local owner = fn
        while owner ~= binding.owner and not owner.captures[binding] do
            owner.upvalues[#owner.upvalues + 1] = binding
            owner.captures[binding] = #owner.upvalues
            owner = owner.parent
        end
    end

    local visit

    local function visitList(items)
        for _, item in ipairs(items or {}) do visit(item) end
    end

    local function visitBlock(block)
        for _, item in ipairs(block.children) do
            if item.kind == "TypeAliasStat" then
                declare(item.name, "alias", "type", nil, true)
            elseif item.kind == "TypeFunctionStat" then
                declare(item.name, "type_function", "type", nil, true)
            end
        end
        visitList(block.children)
    end

    local function visitGenerics(list)
        if not list then return end
        for _, param in ipairs(list.parameters) do
            visit(param.default)
            declare(param.name, "generic", param.dots and "pack" or "type")
        end
    end

    local function visitFunction(body, kind, binding, receiver)
        local outerFloor = captureFloor
        if kind == "type_function" then captureFloor = fn.depth + 1 end
        local outerScope = scope
        local signature
        if body.generics then
            enterScope("signature", body)
            signature = scope
            visitGenerics(body.generics)
        end
        visitList(body.args)
        visit(body.vararg)
        visit(body.returns)
        scope = outerScope
        if binding then
            declare(binding, "local_function", "value")
        end
        if signature then scope = signature end

        enterFunction(kind, body)
        enterScope("function", body)
        if receiver then declare(receiver, "receiver", "value", "self") end
        for _, param in ipairs(body.args) do declare(param.name, "parameter", "value") end
        visit(body.body)
        fn = fn.parent
        scope = outerScope
        captureFloor = outerFloor
    end

    visit = function(node)
        if not node or node.tag ~= "node" then return end
        local kind = node.kind
        if kind == "Block" then
            enterScope("block", node)
            visitBlock(node)
            scope = scope.parent
        elseif kind == "NameExpr" then
            reference(node.token, "value")
        elseif kind == "TypeReference" then
            if node.prefix then reference(node.prefix, "type_module") end
            if node.name.kind == "identifier" then reference(node.name, "type", spelling(node.prefix)) end
            visitList(node.arguments)
        elseif kind == "GenericTypePack" then
            reference(node.name, "pack")
        elseif kind == "TypeAliasStat" then
            enterScope("alias", node)
            visitGenerics(node.generics)
            visit(node.value)
            scope = scope.parent
        elseif kind == "FunctionType" then
            enterScope("function_type", node)
            visitGenerics(node.generics)
            visitList(node.args)
            visit(node.returns)
            scope = scope.parent
        elseif kind == "LocalStat" then
            visitList(node.names)
            visitList(node.values)
            for _, param in ipairs(node.names) do declare(param.name, "local", "value") end
        elseif kind == "LocalFunctionStat" then
            visitFunction(node.body, "function", node.name)
        elseif kind == "FunctionStat" then
            visit(node.name)
            local receiver
            if node.method then
                for _, child in ipairs(node.children) do
                    if spelling(child.tag == "token" and child or nil) == "function" then
                        receiver = child
                        break
                    end
                end
            end
            visitFunction(node.body, "function", nil, receiver)
        elseif kind == "FunctionExpr" then
            visitFunction(node.body, "function")
        elseif kind == "TypeFunctionStat" then
            visitFunction(node.body, "type_function")
        elseif kind == "RepeatStat" then
            enterScope("repeat", node)
            visitBlock(node.body)
            visit(node.condition)
            scope = scope.parent
        elseif kind == "NumericForStat" or kind == "GenericForStat" then
            local names = node.names or {node.name}
            visitList(names)
            if kind == "NumericForStat" then
                visit(node.start)
                visit(node.finish)
                visit(node.step)
            else
                visitList(node.values)
            end
            enterScope("for", node)
            for _, param in ipairs(names) do declare(param.name, "loop", "value") end
            visit(node.body)
            scope = scope.parent
        else
            visitList(node.children)
        end
    end

    enterFunction("chunk", tree)
    enterScope("chunk", tree)
    visitBlock(tree)
    return result
end

return resolve
