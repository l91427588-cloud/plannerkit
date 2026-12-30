
# Contributing

Use Python 3.12 or 3.13. Keep the runtime standard-library-only and the public examples synthetic. Keep policies, provider IO and execution integrations outside the library. Add a focused regression case for a reproduced defect or a new contract.

From the project root run the consolidated release verification with a recent local setuptools build backend:

```sh
python -B tools/verify_release.py
```

The verifier runs the unit and adversarial tests, inspects its source allowlist, builds an sdist and a wheel, and tests installed examples in a separate offline environment. It records exact inventories in dist and never uploads. If setuptools is installed in another approved local environment, set `PLANNERKIT_BUILD_SITE` to that environment's site-packages path for the build subprocess. For source-only development, install the project in editable mode with `pip install --no-deps --no-build-isolation -e .` using an installed build backend.

For an externally contributed patch, confirm you have the right to contribute it and identify any third-party code or data and its license before review. Use fresh synthetic fixtures for reported defects.

When preparing a release, update the changelog and verify the supported Python matrix. Preserve compatibility within a release line where practical and document any public API or wire-format changes. Review public API or wire-format changes with their compatibility and security implications. Do not add private logs, credentials, provider receipts, generated artifacts or customer data to candidate source.
