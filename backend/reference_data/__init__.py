"""Read-only public reference datasets bundled with the API (no database, no network).

Each dataset is a file kept byte-for-byte as received, with its source, year and unit columns,
plus a loader that only parses it: nothing is filled in, interpolated or extrapolated here.
"""
