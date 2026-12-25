"""Multi-GPU portal and elastic bundle scheduling (opt-in, P1).

The single-GPU profile-switching path in :mod:`app.main` remains the default.
This package adds a portal that owns a pool of allowed GPUs and runs one
self-contained bundle per active mode, with leases, pressure eviction and
idle-TTL unload.
"""
