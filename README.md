# ZK-FedChain

**Blockchain-governed federated learning with zero-knowledge verified updates**

CSE 540 &middot; Group 30 &middot; Md Fahim Ul Islam, Faisal Al-Qahtani, Sri Vignesh Madasu, Meshari Alqahtani &middot; Final project (v1.0)

ZK-FedChain lets several organizations train one shared model without pooling
their private data and without trusting a central server. Ethereum smart
contracts take the server's place: they run every training round, accept a
client's update only if it carries a valid **Groth16 zero-knowledge proof**
that the update is within an agreed size bound, keep a tamper-evident history
of global models, and enforce **stake, rewards, penalties and disputes**.
Training, proving, storage and robust aggregation stay off-chain.

---

## Contents

1. [Problem and approach](#1-problem-and-approach)
2. [Architecture](#2-architecture)
3. [Stakeholders and transaction flows](#3-stakeholders-and-transaction-flows)
4. [Smart contracts](#4-smart-contracts)
5. [Repository structure](#5-repository-structure)
6. [Dependencies](#6-dependencies)
7. [Setup](#7-setup)
8. [Usage and deployment](#8-usage-and-deployment)
9. [Testing](#9-testing)
10. [Results](#10-results)
11. [Design decisions and limitations](#11-design-decisions-and-limitations)
12. [Team](#12-team)

---

## 1. Problem and approach

In federated learning (FL), each organization trains on its own data and
shares only a model update. Two trust problems remain:

* **The server.** Whoever runs it decides whose updates count, can change the
  result, and keeps the only record of contributions.
* **The participants.** One member can send a poisoned update, for example a
  backdoor that makes the model misbehave whenever a trigger appears.

ZK-FedChain answers both:

| Trust problem | ZK-FedChain mechanism |
|---|---|
| Who runs the round and records the result? | `RoundManager` contract: public rules, phases and deadlines, model-hash history |
| Was the update within the allowed size? | Groth16 proof of a norm bound, checked on-chain by the verifier contract |
| Can a proof or update be copied or replayed? | Proof bound to the round and the sender's address; commit-reveal |
| Did the aggregator combine updates honestly? | Deterministic Multi-Krum; any member can re-run it and challenge; members vote |
| Why behave? | ETH stake that is slashed for provable misbehaviour; ERC-20 rewards and reputation |

Model weights never go on-chain: the contracts store only Poseidon
commitments, storage identifiers (IPFS CIDs) and model hashes.

## 2. Architecture

![ZK-FedChain architecture](docs/architecture.png)

| Layer | Components |
|---|---|
| On-chain (Solidity, EVM) | `Registry`, `RoundManager`, `Groth16Verifier`, `DisputeResolver`, `FedRewardToken` |
| Zero-knowledge (Circom, snarkjs) | `circuits/norm_bound_template.circom`: range check, squared-norm bound, Poseidon commitment |
| Off-chain (Python, Node) | client, aggregator and challenger nodes in `offchain/zkfed/`; IPFS or a local content-addressed store |

## 3. Stakeholders and transaction flows

| Stakeholder | Role / permission | Transactions |
|---|---|---|
| Consortium admin | `DEFAULT_ADMIN_ROLE` | `Registry.addMember`, `removeMember`, `setMinStake`, `setTreasury`; `RoundManager.setConfig`; `DisputeResolver.setParams` |
| Pauser | `PAUSER_ROLE` | `RoundManager.pause` / `unpause` (emergency stop for new rounds and submissions) |
| Member (data owner) | allow-listed, staked | `Registry.depositStake`, `withdrawStake` |
| Client | member, not this round's aggregator | `RoundManager.submitUpdate` (commitment + proof), `revealUpdate` |
| Aggregator | member picked per round; one backup if it fails | `RoundManager.postAggregate` (+ ETH bond) |
| Challenger / voter | any other member | `DisputeResolver.openChallenge` (+ bond), `castVote`, `resolve` |
| Keeper | anyone | `startRound`, `advancePhase`, `finalizeRound` |
| Protocol contracts | `PROTOCOL_ROLE`, `DISPUTE_RESOLVER_ROLE`, `MINTER_ROLE` | slashing, stake locks, reputation, token minting |

**Round flow.** `Commit -> Reveal -> Aggregate -> Challenge -> Finalized`, with
a `Disputed` phase and a backup-aggregator path when something goes wrong:

1. **Commit.** A client trains locally, quantizes its update, proves with
   Groth16 that its squared norm is at most `normBoundSq`, and calls
   `submitUpdate(round, commitment, proof)`. A failed proof is **slashed**.
2. **Reveal.** After the commit deadline, the client uploads the update and
   reveals its CID and salt. Committed-but-silent clients are **slashed**.
3. **Aggregate.** The aggregator re-checks every revealed file against its
   on-chain commitment, runs Multi-Krum, stores the new model and posts its
   hash with a bond. A timed-out aggregator is slashed and replaced once.
4. **Challenge.** Any member can re-run the aggregation and dispute it. If the
   vote overturns it, the aggregator is slashed, its bond goes to the
   challenger, and a backup aggregator redoes the round.
5. **Finalize.** Accepted clients get FCR tokens and reputation; filtered
   clients lose reputation only (statistical evidence never costs stake).

The full protocol, a sequence diagram and the penalty table are in
[`docs/protocol.md`](docs/protocol.md).

## 4. Smart contracts

| Contract | Responsibility | Key functions | Events |
|---|---|---|---|
| `Registry` | Allow-list, ETH stake, stake locks, slashing, reputation | `addMember`, `depositStake`, `withdrawStake`, `slash`, `lockStake`, `adjustReputation`, `isEligible` | `MemberAdded`, `StakeDeposited`, `StakeLocked`, `Slashed`, `ReputationChanged`, ... |
| `RoundManager` | Round state machine, proof check, model lineage, settlement, backup aggregators, pause | `startRound`, `submitUpdate`, `revealUpdate`, `postAggregate`, `advancePhase`, `finalizeRound`, `setConfig`, `pause` | `RoundStarted`, `UpdateSubmitted`, `ProofRejected`, `AggregatePosted`, `AggregatorReassigned`, `RoundFinalized`, ... |
| `DisputeResolver` | Challenges, voting with quorum, bonds, dispute stake locks | `openChallenge`, `castVote`, `resolve`, `setParams` | `ChallengeOpened`, `VoteCast`, `DisputeResolved`, `ParamsUpdated` |
| `FedRewardToken` | ERC-20 reward token (FCR), minted only by `RoundManager` | `mint` | ERC-20 events |
| `Groth16Verifier` | Generated by snarkjs from the circuit | `verifyProof` | - |
| `MockVerifier` | Development stand-in with the same interface | `verifyProof`, `setResult` | - |

Interfaces for every contract are in `contracts/interfaces/`, shared types in
`contracts/libraries/FedTypes.sol`. All contracts carry NatSpec comments that
explain each function and the design decisions behind it.

**Security practices**

* **Role-based access control** with OpenZeppelin `AccessControl` (roles listed above).
* **Input validation** on every entry point: phase, deadline, membership,
  eligibility, bond amount, accepted-set bitmap, empty fields, zero addresses,
  and configuration ranges (durations, a norm bound that fits the circuit).
* **Structured errors**: custom errors with arguments, e.g. `WrongPhase(expected, actual)`, `WrongBond(expected, sent)`.
* **Reentrancy protection** (`ReentrancyGuard`) and state updates before ETH transfers.
* **Emergency stop** (`Pausable`) that blocks new rounds and submissions but
  never traps an open round or locked stake.
* **Replay protection**: the proof's public signals (bound, round, sender) come
  from contract state, so a proof cannot be reused by another member or in
  another round.
* **Bounded verification**: the verifier runs with a fixed gas budget
  (`VERIFY_GAS_LIMIT`) inside `try/catch`; a malformed or reverting proof is
  rejected and slashed at a bounded cost, and a transaction with too little gas
  reverts with `InsufficientGas` instead of slashing an honest client.
* **Stake locks**: clients' and aggregators' stake stays locked until a round
  can no longer be disputed, so nobody can withdraw ahead of a penalty.

## 5. Repository structure

```
zk-fed/
├── contracts/
│   ├── interfaces/              # IRegistry, IRoundManager, IDisputeResolver, IGroth16Verifier, IFedRewardToken
│   ├── libraries/FedTypes.sol   # Phase, Proof, RoundConfig, Round, Submission, Dispute
│   ├── Registry.sol
│   ├── RoundManager.sol
│   ├── DisputeResolver.sol
│   ├── FedRewardToken.sol
│   ├── mocks/MockVerifier.sol
│   ├── test/FixtureGroth16Verifier.sol   # real verifier used by the real-proof tests
│   └── verifier/                # Groth16Verifier.sol is generated here by the circuit build
├── circuits/
│   ├── norm_bound_template.circom        # the circuit: range check, norm bound, Poseidon commitment
│   ├── norm_bound.circom                 # 1,024-value instance
│   └── build_circuit.sh                  # compile, trusted setup, export verifier
├── offchain/
│   ├── zkfed/                   # client, aggregator, challenger, chain, storage, prover, training, attacks
│   ├── js/                      # Node helpers: batch prover, Poseidon commitment
│   ├── experiments/run_attacks.py
│   ├── run_e2e.py               # full protocol on a local chain with real proofs
│   └── tests/
├── scripts/
│   ├── deploy.js                # deploy + wire roles; writes deployments/<network>.json
│   ├── demo.js                  # narrated terminal demo of all stakeholder interactions
│   └── make-proof-fixtures.js
├── test/                        # Hardhat test suites + real-proof fixtures
├── docs/                        # architecture figure, protocol notes, results
└── .github/workflows/ci.yml     # runs both test suites on every push
```

## 6. Dependencies

All tools are free and open source.

| Area | Tool | Version |
|---|---|---|
| Runtime | Node.js, npm | Node 18+ (tested with 20 and 22) |
| Contracts | Solidity, Hardhat, Hardhat Toolbox (ethers v6, chai matchers, gas reporter, solidity-coverage) | solc 0.8.24, Hardhat 2.x |
| Contract libraries | OpenZeppelin Contracts (`AccessControl`, `Pausable`, `ReentrancyGuard`, `ERC20`) | 5.x |
| Zero-knowledge | circom, circomlib, circomlibjs, snarkjs | circom 2.1.x, snarkjs 0.7.x |
| Off-chain | Python, numpy, scikit-learn, web3.py, requests, matplotlib, pytest | Python 3.10+ |
| Storage | IPFS (Kubo), optional; a local content-addressed store is used otherwise | |
| Optional model | PyTorch, transformers, peft, datasets (DistilBERT + LoRA on SST-2) | |

## 7. Setup

```bash
git clone https://github.com/Fahim-ok/zk-fed.git
cd zk-fed

npm install                         # Hardhat, OpenZeppelin, snarkjs, circomlib(js)
npx hardhat compile

python -m venv .venv && source .venv/bin/activate   # Windows: .venv\Scripts\activate
pip install -r offchain/requirements.txt
```

To build the circuit you also need circom: `cargo install --git https://github.com/iden3/circom.git`,
or use the WebAssembly build with `CIRCOM="npx circom2"`.

## 8. Usage and deployment

### 8.1 Terminal demo (nothing else to start)

```bash
npm run demo                    # two rounds on Hardhat's built-in chain, about 20 s
SKIP_DISPUTE=1 npm run demo     # round 1 only
DEMO_DELAY_MS=800 npm run demo  # slower output for presentations
DEMO_STEP=1 npm run demo        # waits for Enter before each step
```

The demo prints each stakeholder action: deployment, members joining and
staking, aggregator selection, accepted proofs, a slashed invalid proof,
reveals, Multi-Krum filtering, rewards, and a second round where a cheating
aggregator is challenged, voted down, slashed and replaced by a backup.

To see every transaction as the chain executes it, run the demo against a
separate node: `npx hardhat node` in one terminal, then
`npx hardhat run scripts/demo.js --network localhost` in another. The node's
terminal prints each call (for example `RoundManager#submitUpdate`) with its
transaction hash, gas used and block number. On Windows PowerShell, set the
options first: `$env:DEMO_STEP=1; npx hardhat run scripts/demo.js --network localhost`.

### 8.2 Local deployment

```bash
npx hardhat node                                         # terminal 1
npx hardhat run scripts/deploy.js --network localhost    # terminal 2
```

`deploy.js` deploys the verifier (mock locally unless `USE_REAL_VERIFIER=true`),
the token, `Registry`, `RoundManager` and `DisputeResolver`, grants all roles,
and writes the addresses to `deployments/localhost.json` for the Python nodes.
Optional environment variables: `NORM_BOUND_SQ`, `GENESIS_MODEL_HASH`, `GENESIS_MODEL_CID`.

### 8.3 Build the circuit and the real verifier

```bash
npm run circuit:build              # or: CIRCOM="npx circom2" npm run circuit:build
npx hardhat compile                # now includes contracts/verifier/Groth16Verifier.sol
```

The 1,024-value circuit has about 57,000 constraints. The script runs a
development trusted setup (about 20-25 minutes on a laptop); putting a public
Powers of Tau file at `circuits/build/pot_final.ptau` skips most of it. Larger
models: `DIM=32768 PTAU_POWER=21 npm run circuit:build` with `FED_CIRCUIT_DIM=32768`.

### 8.4 End-to-end run with real proofs

```bash
npx hardhat node          # terminal 1
npm run e2e               # terminal 2 (python -m offchain.run_e2e)
```

Seven organizations (two of them malicious) run eight rounds as separate
accounts (about 3 minutes). Every client trains, generates a real Groth16 proof, submits and
reveals; the aggregator checks every revealed file against its Poseidon
commitment and runs Multi-Krum; in round 3 the aggregator cheats and is
challenged, voted down and replaced. Options: `--rounds`, `--members`,
`--cheat-round`, `--mock` (no circuit needed). Results: `docs/results/e2e_results.md`.

### 8.5 Attack experiments

```bash
npm run experiments       # python -m offchain.experiments.run_attacks (about 10 s)
```

Writes `docs/results/attack_results.{md,csv,png}`.

### 8.6 Sepolia testnet

```bash
cp .env.example .env      # SEPOLIA_RPC_URL and a test-only PRIVATE_KEY with Sepolia ETH
npm run circuit:build && npx hardhat compile
npm run deploy:sepolia
```

Off-chain nodes target another network with `FED_NETWORK=sepolia FED_RPC_URL=... FED_PRIVATE_KEY=...`;
on non-development chains they wait for real deadlines instead of advancing time.
The same contracts run unchanged on a permissioned Hyperledger Besu network (`BESU_RPC_URL`).

### 8.7 Optional: DistilBERT + LoRA on SST-2

`offchain/zkfed/training.py` includes `SST2LoRATask` (rank-4 LoRA on the query
and value projections of the last two layers plus the classifier: 26,114
values). It needs PyTorch, transformers, peft, datasets and the Hugging Face
Hub, and a circuit built with `DIM=32768`. The default `digits` task keeps every
run reproducible on a laptop and fits the 1,024-value circuit.

## 9. Testing

```bash
npm test                  # Hardhat tests (contracts with mock and real verifier)
npm run coverage          # solidity-coverage report
npm run test:python       # pytest (off-chain code)
```

**46 Hardhat tests** and **15 pytest tests**, all passing; GitHub Actions runs
both suites and the coverage report on every push.

| Suite | Tests | What it covers |
|---|---|---|
| `test/Registry.test.js` | 10 | membership (admin only), zero-address and zero-amount checks, staking, withdrawal locks, slashing caps, reputation, governance events |
| `test/RoundManager.test.js` | 21 | full rounds and model chaining, empty rounds, invalid and reverting proofs, insufficient gas, duplicate / late / non-member / under-staked / aggregator submissions, wrong-phase calls, reveal checks and no-reveal slashing, bond and accepted-set validation, aggregator timeout with backup, pause, config validation |
| `test/DisputeResolver.test.js` | 8 | who may challenge, one vote per eligible non-party member, voting deadline, overturn with backup aggregator, double overturn, tie and missing quorum, parameter validation |
| `test/RealVerifier.test.js` | 7 | real snarkjs proofs against the generated verifier: valid proof accepted; proof replayed by another member, changed commitment, round-1 proof in round 2 and malformed curve points all rejected and slashed |
| `offchain/tests/` (pytest) | 15 | deterministic integer Multi-Krum, trimmed mean and mean; quantization and field encoding; Poseidon commitment equal to the circuit's output and bound to salt, round and client; content-addressed storage; non-IID data split; local training and attack behaviours |

Solidity coverage (`npm run coverage`, generated verifiers excluded):

| Contract | Statements | Branches | Functions | Lines |
|---|---|---|---|---|
| `Registry` | 100% | 86% | 100% | 100% |
| `RoundManager` | 97.8% | 76.1% | 100% | 100% |
| `DisputeResolver` | 97.7% | 85.2% | 100% | 100% |
| `FedRewardToken` | 100% | 100% | 100% | 100% |
| **All files** | **98.3%** | **80.4%** | **100%** | **100%** |

The real-proof fixtures (`test/fixtures/proofs.json` and
`contracts/test/FixtureGroth16Verifier.sol`) come from one circuit build, so
these tests run without circom. After rebuilding the circuit, refresh them
with `node scripts/make-proof-fixtures.js`.

## 10. Results

### 10.1 Attack experiments

Digits task, 10 clients (2 malicious), 30 rounds, mean of 3 seeds:

| Attack | Plain averaging | ZK bound only | Multi-Krum only | **ZK-FedChain** |
|---|---|---|---|---|
| None (accuracy) | 94.1% | 94.1% | 92.1% | 92.1% |
| Label flip (accuracy) | 78.0% | 78.0% | 92.6% | 91.3% |
| Boosted backdoor (backdoor success) | 100% | **0%** (all 60 updates rejected by the proof) | 0% | 0.1% |
| Adaptive backdoor that stays under the bound (backdoor success) | 99.9% | 99.9% | **0%** | 0% |

![Attack results](docs/results/attack_results.png)

The two layers are complementary: the proof stops large poisoned updates and
gets their senders slashed, while Multi-Krum catches attacks that stay under
the bound. Only the combination stops every attack tested. Full table with
standard deviations: [`docs/results/attack_results.md`](docs/results/attack_results.md).

### 10.2 End-to-end run and gas

`npm run e2e` on a local Hardhat chain with the real Groth16
verifier: 7 organizations, one boosted-backdoor attacker (Hospital-B), one
adaptive-backdoor attacker (Bank-C), and an aggregator that posts a wrong model
in round 3. 41 real proofs were generated and verified on-chain.

| Round | Aggregator | Accepted updates | Rejected by proof (slashed) | Dispute | Test accuracy | Backdoor success |
|---|---|---|---|---|---|---|
| 1 | Lab-F | 3 | Hospital-B | - | 20.9% | 0.0% |
| 2 | Hospital-B | 4 | - | - | 46.9% | 0.0% |
| 3 | Clinic-E (backup) | 3 | Hospital-B | Hospital-A's model overturned | 64.2% | 0.0% |
| 4 | Bank-C | 3 | Hospital-B | - | 64.9% | 0.5% |
| 5 | Insurer-D | 3 | Hospital-B | - | 70.9% | 0.0% |
| 6 | Pharma-G | 3 | Hospital-B | - | 71.6% | 0.0% |
| 7 | Pharma-G | 3 | Hospital-B | - | 73.1% | 0.2% |
| 8 | Clinic-E | 3 | Hospital-B | - | 74.9% | 0.0% |

* Hospital-B could not prove its oversized update, was slashed in every round
  it took part in, and ended at 0.015 ETH, below the 0.02 ETH minimum, so it is
  excluded from later rounds.
* Bank-C's adaptive backdoor passed the proof but was filtered by Multi-Krum
  every time (reputation -7, no client rewards). Backdoor success stayed at or
  below 0.5%.
* In round 3 Hospital-A posted a wrong model; another member recomputed the
  aggregate, challenged, and the vote overturned it. Hospital-A lost stake and
  its bond, and the backup aggregator Clinic-E finished the round, so the honest
  clients were still rewarded.
* Proof generation (snarkjs, 1,024-value update) averaged **3.8 s** per proof.

Median gas per call in this run:

| Function | Gas |
|---|---|
| `RoundManager.submitUpdate` (with Groth16 verification) | 355,161 |
| `RoundManager.revealUpdate` | 146,368 |
| `RoundManager.postAggregate` | 231,054 |
| `RoundManager.finalizeRound` (rewards for all accepted clients) | 217,978 |
| `RoundManager.startRound` | 144,426 |
| `RoundManager.advancePhase` | 45,244 |
| `DisputeResolver.openChallenge` (includes stake locks) | 440,602 |
| `DisputeResolver.castVote` | 66,074 |
| `DisputeResolver.resolve` | 175,270 |
| `Registry.addMember` | 97,231 |
| `Registry.depositStake` | 47,531 |

Full output: [`docs/results/e2e_results.md`](docs/results/e2e_results.md) and `e2e_results.json`.

### 10.3 Gas as the number of clients grows

`npm run gas-scaling` (about 20 s) runs rounds with 4 to 255 clients and
measures every call. Real Groth16 verification adds 206,094 gas to each
`submitUpdate`.

| Clients | `finalizeRound` | `openChallenge` | Whole round | Per client |
|---|---|---|---|---|
| 4 | 321,906 | 332,159 | 2.69M | 673k |
| 16 | 1,003,698 | 459,212 | 9.40M | 587k |
| 64 | 3,730,866 | 967,472 | 36.2M | 566k |
| 255 | 14,582,722 | 2,990,634 | 142.9M | 560k |

`finalizeRound` grows by about 56.8k gas per client. At 255 clients it uses
87% of the 16.78M per-transaction gas cap (EIP-7825), so the 256-submission
limit of the accepted-set bitmap keeps every call under the cap. Deploying all
five contracts costs 8.19M gas once. Full table:
[`docs/results/gas_scaling.md`](docs/results/gas_scaling.md).

## 11. Design decisions and limitations

**Decisions**

* *Prove a norm bound, not training.* Proving full training is far too slow
  for every round; a norm bound on a committed update is cheap (about 57k
  constraints) and blocks model-replacement attacks.
* *Verify on-chain, aggregate off-chain.* The contract checks each proof;
  Multi-Krum is deterministic (integer arithmetic) and checked optimistically
  through disputes.
* *Penalties follow evidence.* Failed proofs, missing reveals, timeouts and
  overturned aggregates are slashed; being filtered by Multi-Krum only lowers
  reputation, because honest clients with unusual (non-IID) data can be filtered too.
* *Backup aggregator.* A failed or dishonest aggregator is replaced once, so
  honest clients' work in that round is not wasted.

**Limitations**

* Aggregator selection uses `block.prevrandao`, which block proposers can bias;
  a public deployment should use a VRF.
* Disputes are settled by a member vote (honest-majority assumption); an
  interactive verification game would remove it.
* The development trusted setup is single-party; production needs a public
  Powers of Tau and a multi-party phase-2 ceremony.
* Revealed updates are visible to members; protection against
  gradient-inversion attacks (secure aggregation, differential privacy) is out of scope.

## 12. Team

Md Fahim Ul Islam led the project and did all of the code, the
implementation and the major writing. The other members helped discuss the
idea and helped with some of the writing.

| Member | Contribution |
|---|---|
| Md Fahim Ul Islam (lead) | Project lead. All code and implementation: smart contracts and interfaces, tests and deployment scripts, Circom circuit and trusted setup, verifier integration, off-chain nodes, end-to-end run and experiments. Major writing: proposal, README and documentation. Literature review and team meetings. |
| Faisal Al-Qahtani | Helped discuss the project idea and helped with some of the writing |
| Sri Vignesh Madasu | Helped discuss the project idea and helped with some of the writing |
| Meshari Alqahtani | Helped discuss the project idea and helped with some of the writing |

## License

MIT. See [LICENSE](LICENSE).
