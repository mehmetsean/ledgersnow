# Contributing

Outside code contributions are not accepted, as the README says under License. Bug reports by issue are welcome.

## Reporting a bug

Open an issue with:

- the exact command you ran and its output
- what you expected
- your operating system and the versions of Python and uv

Do not include account names, user names, keys or real data. For anything private, follow [SECURITY.md](SECURITY.md).

## Checks the maintainer runs

```
make setup
make check
```

Every change goes through a pull request, and the `ci` workflow runs the same checks. No test or workflow connects to Snowflake.
