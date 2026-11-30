# Contributing to CodeHunter

Start with a [good first issue](https://github.com/JusticeGG-dev/CodeHunter/labels/good%20first%20issue), or post an integration question in [Discussions](https://github.com/JusticeGG-dev/CodeHunter/discussions). English is preferred for public collaboration. Spanish is welcome.

1. Fork the repository and create a topic branch.
2. Describe the problem and reproduce it with a small synthetic or appropriately licensed fixture. Share the platform, Python and FFmpeg versions, engine options and expected versus observed behavior.
3. Install the package and run `python -m unittest -v` on the validated Apple Silicon setup. `python -m unittest -v tests.test_core` exercises the engine contract with test doubles. Report the specific checks you ran.
4. Open a pull request with the linked issue, test evidence and any changes to compatibility or result formats. Contributions are reviewed by [@Bythron](https://github.com/Bythron), the project maintainer.
5. External engine packages can use the [engine SDK](docs/engine-sdk.md). Open a discussion if a new capability requires changing the contract.

Submit material you have permission to distribute under the project license. Use authorized media and fixtures without personal data, credentials, access URLs or copyrighted third-party content. Report security concerns through the [security policy](SECURITY.md).
