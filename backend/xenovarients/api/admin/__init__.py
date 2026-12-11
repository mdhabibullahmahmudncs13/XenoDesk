"""Platform admin API.

Physically separate from the tenant API: different prefix, different auth,
different RBAC. A tenant token can never reach a route in this package.
"""
