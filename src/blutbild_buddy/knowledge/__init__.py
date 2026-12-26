"""Everything medical: units, markers, ranges, limits and rules.

It is data, not code. `shipped.json` comes with the app. A newer package can be
loaded as a file, and admins can change single entries.

- model.py   the format of a package
- checks.py  what must be true before a package is used
- lookup.py  finds markers, converts units and picks the default range
- store.py   keeps the package and local changes in the database
"""
