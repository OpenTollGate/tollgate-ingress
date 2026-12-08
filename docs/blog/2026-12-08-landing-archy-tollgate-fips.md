# Landing Archy's TollGate and FIPS work: five reviewable units, four scope questions, and an honest evidence trail

*2026-12-08 — notes for the [Archy](https://github.com/felixfelix-bot/archy-fork) maintainers and anyone reviewing the TollGate/FIPS integration work.*

## Why this work exists

Archipelago is not "another Bitcoin node." It is a Bitcoin node designed to run over its own communications infrastructure: TollGate for paid network access, FIPS for encrypted mesh transport, and LoRa/FLRC radios for the last mile. The point is a node that keeps working when connectivity is censored, throttled, or shut down. Good UX is part of that thesis; a tool that only an engineer can provision is not infrastructure for activists, journalists, or local operators.

I met Shadrach and Zaza at Sovereign Engineering and have been contributing to the Archy gateway and the FIPS/LR2021 transport work because I want TollGate to be well integrated, not bolted on.

## The state we found

The work existed, but not in a form upstream could review:

- an 81-commit integration branch, 33 files, +14,105/−735, based on `fcc18b39` (2026-10-11);
- upstream ngit `main` had moved **738 commits** to `ab34e09e` (2026-12-02);
- a merge probe conflicted in **6 files**, including `OpenWrtGateway.vue`, `nodogsplash.rs`, `interfaces.rs`, and `tollgate/mod.rs`;
- installer PR #169 was stale, carried a license commit already merged as #168, and was missing the last five fixes;
- the FIPS pin existed only on the GitHub mirror, not ngit;
- the Seeed LR2021 work existed on a license-snapshot fork, not as a PR.

Rebasing the monolith would have produced one unreviewable PR and hidden the real design questions. So the plan became: **don't rebase the branch; rebase the units.**

## The approach

1. Base every unit on current ngit `main` (`ab34e09e`), not the stale GitHub mirror.
2. Cherry-pick only the commits for one behaviour.
3. Run the focused tests.
4. Open a **draft ngit proposal** with a cover note that says the work may be outdated, needs testing, and is for feedback only.
5. For the units that need a deliberate port or a maintainer decision, open an **issue** instead of a non-building PR.
6. Avoid duplicates: #168, #170, module #1207, and the old fork PRs are linked, not resubmitted.

One practical detail: ngit records a `branch-name` tag from the branch checked out when you push. The first attempt pushed all five branches from the main worktree, so all five proposals claimed `feat/one-provisioning-engine` and GitWorkshop could not list them separately. Re-pushing each branch from its own worktree fixed the metadata. The raw `kind:1618` events now carry unique branch names.

## The five surfaced units

- **TollGate v0.6.0 verified install** — pin, target-qualified assets, SHA256SUMS, version-aware install, readback, post-install proof. 76 `archipelago-openwrt` tests pass. [Draft](https://gitworkshop.dev/nevent1qqsz508lfkan7u836nalx56mpt3g5y6xefxu994ysxldttn65hmaq4spz3mhxue69uhhyetvv9ujumn8d96zuer9wcq35amnwvaz7tm5dpjkvmmjv4ehgtnwdaehgu339e3k7mgzyraz8c8ycar098zakta73threxhpy8fgx3xwpqqcay6vdg4kzwxjkc99r29)
- **FIPS daemon v0.5.3 pin and schema migration** — `node.lookup.*`/`node.rendezvous.*`, contract fixtures, updater cap. [Draft](https://gitworkshop.dev/nevent1qqswmqksgg8mmfkpaned6h4ma5dc4daqecwkj5hqnwt2y5sjcwre65gpz3mhxue69uhhyetvv9ujumn8d96zuer9wcq35amnwvaz7tm5dpjkvmmjv4ehgtnwdaehgu339e3k7mgzyraz8c8ycar098zakta73threxhpy8fgx3xwpqqcay6vdg4kzwxjk9y7x6e)
- **FIPS single supervisor** — mask the packaged unit so `archipelago-fips.service` is the only supervisor. [Draft](https://gitworkshop.dev/nevent1qqstnyrncfmrfww8zpzutrpg6ahvfzxkw7gsx8f79n7vput9y8y8adgpz3mhxue69uhhyetvv9ujumn8d96zuer9wcq35amnwvaz7tm5dpjkvmmjv4ehgtnwdaehgu339e3k7mgzyraz8c8ycar098zakta73threxhpy8fgx3xwpqqcay6vdg4kzwxjkrez4na)
- **Paid-bridge derivation** — resolve the bridge that actually carries the paid AP (`br-lan` on the tested GL-MT3000) instead of hardcoding `br-tollgate`; refuse to rewrite when nothing resolves. [Draft](https://gitworkshop.dev/nevent1qqs2tvg02nruta78fpegx6ztt0hgpe9sgsk05cka6g483z45nfx3y6gpz3mhxue69uhhyetvv9ujumn8d96zuer9wcq35amnwvaz7tm5dpjkvmmjv4ehgtnwdaehgu339e3k7mgzyraz8c8ycar098zakta73threxhpy8fgx3xwpqqcay6vdg4kzwxjkqd54ed)
- **LoRa deferral** — a shared `routerWorkInProgress` flag so a detected radio cannot hijack a router flash/provision with a modal or route change. [Draft](https://gitworkshop.dev/nevent1qqsrg59tdyc6nd6trapnvk3zdw7tcgmcyge6stxs7dd439vxd3naxxgpz3mhxue69uhhyetvv9ujumn8d96zuer9wc3v9wc9)

All five are drafts. They are visible so maintainers can pick, reject, split, or rework them — not because they are ready to merge.

## The four scope questions

These are issues, not PRs, because each needs a decision before code:

- **A2 one provisioning engine** — should Archy own the installer client and firewall module, or call the installer daemon? [Issue](https://gitworkshop.dev/nevent1qqsv5v5733x2up2qv2xskfule8ad5a2uts090zwsalzn6nnkg0rfajqpz3mhxue69uhhyetvv9ujumn8d96zuer9wch0jz7r)
- **A3 post-flash root access** — split backend credential/host-key/root-password work from the UI recovery flow. [Issue](https://gitworkshop.dev/nevent1qqsrjalxfqf7fkuxtg4ge6a9ath2pf83nlft9u4pwp5k5kc2nclww3spz3mhxue69uhhyetvv9ujumn8d96zuer9wcey7m64)
- **A4 WAN wizard** — blocked on the installer `/api/wifi-test` endpoint; land the endpoint, then the Rust, then the UI. [Issue](https://gitworkshop.dev/nevent1qqsrkup3vx2ke8wrfh9fara2acp5xfz0d44n0rrsq02zkgag9usfmtcpz3mhxue69uhhyetvv9ujumn8d96zuer9wcnla5rq)
- **A6 gateway/mint/wallet UX** — is this product surface in scope? If yes, split it into gateway selection, mints, pricing, and wallet/drain. [Issue](https://gitworkshop.dev/nevent1qqszgvx3x5vgftt3trhzcjvlrhj3ct72my37et09qh2mlg78w9q2xcspz3mhxue69uhhyetvv9ujumn8d96zuer9wcm55mz9)

## What is verified, and what is not

Verified in this rebase:

- 76 `archipelago-openwrt` tests for the v0.6.0 unit;
- 5 tests for the paid-bridge unit;
- 1 focused Vitest for LoRa deferral;
- `cargo check` for the FIPS pin reaches only a pre-existing unstable `atomic_try_update` in `monitoring/store.rs`, unrelated to FIPS.

Not verified, and not claimed:

- no from-scratch destructive flash on the final hardware;
- no real TollGate install, portal payment, Cashu settlement, or wallet drain;
- no `wallet.db`/proof preservation after a drain;
- no physical-router validation of the v0.6.0 branch;
- LR2021 is **25 kbit/s at 0% UDP loss**, not 2.6 Mbit/s; `iperf3` bulk is still 0 bytes; the 2.4 GHz strict gate still fails.

That distinction matters. A signed price only proves an npub made a claim. A raw FLRC rate is not application throughput. A draft PR is not a merged feature.

## Why this is useful to Archy

- It turns a 14,000-line branch into units a maintainer can review in an afternoon.
- It preserves the old work without forcing a rebase that would bury the design decisions.
- It gives the maintainers explicit questions for the parts that need product judgement.
- It avoids duplicate work: the merged module contract, the installer license PR, and the Cobrador identity PR are linked, not repeated.
- It keeps the evidence honest, so the parts that are not ready are visibly not ready.

## Links

- Handover and checklist: `nostr:nevent1qqsygdqsjjsd8zv0lle0gapuf6hj76utaxqx7h5cfljvafz0h82qaqqpp4mhxue69uhkummn9ekx7mqprpmhxue69uhhyetvv9ujuumwdae8gtnnda3kjctvqy8hwumn8ghj7mn0wd68ytnddaksyg8rfwjnwqwjm72d9dsg3zw5zfjw04sjfpcrunesjzfddac96rvl3uk9gyd5`
- ngit PR list: https://gitworkshop.dev/npub1w3sqdkrhn0gyuvsex32effzgnfpyde6qrrc4u467flg5e9txh4wsfn5vjg/relay.ngit.dev/archy/prs
- Installer drafts: [#173](https://github.com/OpenTollGate/tollgate-installer/pull/173), [#174](https://github.com/OpenTollGate/tollgate-installer/pull/174), [#175](https://github.com/OpenTollGate/tollgate-installer/pull/175), [#176](https://github.com/OpenTollGate/tollgate-installer/pull/176); core [#169](https://github.com/OpenTollGate/tollgate-installer/pull/169)
- Module: https://github.com/OpenTollGate/tollgate-module-basic-go/pull/1207
- LR2021 report: https://github.com/c03rad0r/balloon-fresh-license-20261104/blob/dc72bab2a415de683bd5ff315c939cf53ca98590/reference/fips-lr2021/docs/SEEED-LR2021-EVK-FIPS-HALF-DUPLEX-2026-11-22.md
- LR2021 bench results: https://github.com/c03rad0r/balloon-fresh-license-20261104/blob/dc72bab2a415de683bd5ff315c939cf53ca98590/reference/fips-lr2021/docs/SEEED-LR2021-EVK-BENCH-RESULTS-2026-11-22.md
- Test harness: https://github.com/c03rad0r/archy-test-harness
