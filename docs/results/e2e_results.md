End-to-end run: 8 rounds, 7 members, verifier: Groth16Verifier (real proofs).

Proof generation (snarkjs, 1,024-value update): 3767 ms on average over 41 proofs.

| Round | Aggregator | Accepted | Rejected by proof (slashed) | Excluded (stake below minimum) | Dispute | Test accuracy | Backdoor success |
|---|---|---|---|---|---|---|---|
| 1 | Lab-F | 3 | Hospital-B | - | - | 20.9% | 0.0% |
| 2 | Hospital-B | 4 | - | - | - | 46.9% | 0.0% |
| 3 | Clinic-E | 3 | Hospital-B | - | Hospital-A overturned, backup aggregated | 64.2% | 0.0% |
| 4 | Bank-C | 3 | Hospital-B | - | - | 64.9% | 0.5% |
| 5 | Insurer-D | 3 | Hospital-B | - | - | 70.9% | 0.0% |
| 6 | Pharma-G | 3 | Hospital-B | - | - | 71.6% | 0.0% |
| 7 | Pharma-G | 3 | Hospital-B | - | - | 73.1% | 0.2% |
| 8 | Clinic-E | 3 | Hospital-B | - | - | 74.9% | 0.0% |

| Member | Behaviour | Stake (ETH) | Reputation | Rewards (FCR) |
|---|---|---|---|---|
| Hospital-A | honest (posted a wrong model as aggregator in round 3) | 0.040 | -3 | 70 |
| Hospital-B | boosted_backdoor | 0.015 | 0 | 5 |
| Bank-C | adaptive_backdoor | 0.050 | -7 | 5 |
| Insurer-D | honest | 0.050 | 7 | 75 |
| Clinic-E | honest | 0.050 | 1 | 50 |
| Lab-F | honest | 0.050 | 7 | 75 |
| Pharma-G | honest | 0.050 | -6 | 10 |

| Function | Median gas |
|---|---|
| `DisputeResolver.castVote` | 66,074 |
| `DisputeResolver.openChallenge` | 440,602 |
| `DisputeResolver.resolve` | 175,270 |
| `Registry.addMember` | 97,231 |
| `Registry.depositStake` | 47,531 |
| `RoundManager.advancePhase` | 45,244 |
| `RoundManager.finalizeRound` | 217,978 |
| `RoundManager.postAggregate` | 231,054 |
| `RoundManager.revealUpdate` | 146,368 |
| `RoundManager.startRound` | 144,426 |
| `RoundManager.submitUpdate` | 355,161 |
