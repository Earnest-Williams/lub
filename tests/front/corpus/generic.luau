-- GenericList becomes generic and generic-pack arrays.
return function<T, U...>(a: T, ...: U...): U... return ... end
