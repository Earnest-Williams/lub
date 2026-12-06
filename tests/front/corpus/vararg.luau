-- VarargExpr is valid inside a variadic function.
return (function(...) return ... end)
