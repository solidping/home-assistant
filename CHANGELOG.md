# Changelog

## [0.3.0](https://github.com/solidping/home-assistant/compare/v0.2.0...v0.3.0) (2027-01-01)


### Features

* **Ready for upcoming SolidPing versions**: the integration now subscribes by name to the live events it uses (checks created, updated, deleted or changing status, and new results) instead of relying on the `results` event, which SolidPing is deprecating. Status changes still refresh at once, and new results at most every 30 seconds. Servers older than SolidPing 0.82 keep working as before ([#10](https://github.com/solidping/home-assistant/issues/10)) ([f2a2b55](https://github.com/solidping/home-assistant/commit/f2a2b5535d05d881249881d4c283569182b97a3e))

## [0.2.0](https://github.com/solidping/home-assistant/compare/v0.1.1...v0.2.0) (2026-12-22)


### Features

* **Connect without an API token**: enter the server address, pick the organization in SolidPing and click **Approve**, and Home Assistant finishes the setup. Renewing an expired access and reconfiguring work the same way. With SolidPing 0.74 or later, the browser returns to Home Assistant by itself through My Home Assistant; otherwise, you compare a code and the integration waits for the approval. The token field stays, now optional ([#5](https://github.com/solidping/home-assistant/issues/5)) ([2ef40ce](https://github.com/solidping/home-assistant/commit/2ef40ce3ec0e22178cbe7500558c58a351622074))

## [0.1.1](https://github.com/solidping/home-assistant/compare/v0.1.0...v0.1.1) (2026-12-22)


### Bug Fixes

* say why a token is refused and where the organization comes from ([#2](https://github.com/solidping/home-assistant/issues/2)) ([5b5f7c9](https://github.com/solidping/home-assistant/commit/5b5f7c9dd071345b7283a15696c337eadb50f010))

## 0.1.0 (2026-12-22)


### Features

* Home Assistant integration for SolidPing ([a7a5ea9](https://github.com/solidping/home-assistant/commit/a7a5ea99e65eed33ad91fd09f2efcddbb60b0b1e))
