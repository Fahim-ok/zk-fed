# ZK-FedChain round protocol

This note describes how the contracts and off-chain nodes interact in one
training round `r`. Function names refer to `contracts/interfaces/`.

## Roles

| Role | Who | Main calls |
|------|-----|-----------|
| Admin | Consortium governance (a multisig in practice), `DEFAULT_ADMIN_ROLE` | `Registry.addMember` / `removeMember`, `RoundManager.setConfig`, `DisputeResolver.setParams` |
| Pauser | Emergency operator, `PAUSER_ROLE` | `RoundManager.pause` / `unpause` (blocks new rounds and submissions only) |
| Client | Any staked member with private data | `submitUpdate`, `revealUpdate` |
| Aggregator | One staked member, picked by `RoundManager` each round (plus at most one backup) | `postAggregate` |
| Challenger / voter | Any other staked member | `DisputeResolver.openChallenge`, `castVote`, `resolve` |
| Anyone | Keeper that moves deadlines forward | `startRound`, `advancePhase`, `finalizeRound` |

## Phases

```
None -> Commit -> Reveal -> Aggregate -> Challenge -> Finalized
                              ^    |         |
                              |    |         +-> Disputed -> Finalized          (aggregate upheld)
                              |    |                  |
                              +----+------------------+  backup aggregator      (timeout or overturned)
```

| Phase | Ends when | What happens on exit |
|-------|-----------|----------------------|
| Commit | `commitDeadline` passes (`advancePhase`) | Round closes early if nobody submitted |
| Reveal | `revealDeadline` passes (`advancePhase`) | Clients that committed but did not reveal are slashed |
| Aggregate | aggregator calls `postAggregate`, or `aggregateDeadline` passes | On timeout the aggregator is slashed and one backup aggregator gets a fresh window; if the backup also fails, the round closes unchanged |
| Challenge | `challengeDeadline` passes (`finalizeRound`) or a challenge is opened | Rewards paid, model hash recorded |
| Disputed | `DisputeResolver.resolve` after the voting deadline | Aggregate upheld (majority with quorum not reached, or a tie) -> normal settlement, challenger's bond to the aggregator; overturned -> aggregator slashed, its bond to the challenger, round returns to Aggregate with a backup aggregator |

## Sequence

```mermaid
sequenceDiagram
    participant C as Client
    participant RM as RoundManager
    participant V as Groth16Verifier
    participant R as Registry
    participant I as IPFS
    participant A as Aggregator
    participant D as DisputeResolver

    Note over RM: startRound() picks aggregator, sets deadlines
    C->>C: LoRA fine-tune, quantize update, snarkjs proof
    C->>RM: submitUpdate(r, commitment, proof)
    RM->>V: verifyProof(proof, [commitment, B^2, r, sender])
    alt proof invalid
        RM->>R: slash(client, INVALID_PROOF)
    else proof valid
        RM->>R: lockStake(client)
    end
    C->>I: upload update file
    C->>RM: revealUpdate(r, CID, salt)
    A->>I: fetch revealed updates
    A->>A: re-check commitments, Multi-Krum
    A->>I: upload global adapter
    A->>RM: postAggregate(r, modelHash, CID, acceptedBitmap) + bond
    opt member disagrees
        D->>RM: markDisputed(r)
        Note over D: members re-run aggregation and vote
        D->>RM: resolveDispute(r, upheld, challenger)
    end
    RM->>R: adjustReputation(...)
    Note over RM: finalizeRound mints FCR rewards, refunds bond, records modelHash
```

## Penalties follow the evidence

| Event | Evidence | Penalty |
|-------|----------|---------|
| Proof fails `verifyProof` | Cryptographic, checked by the contract | Stake slashed (`invalidProofPenalty`) |
| Commitment never revealed | Checked by the contract | Stake slashed (`noRevealPenalty`) |
| Aggregator never posts | Checked by the contract | Stake slashed (`aggregatorTimeoutPenalty`) |
| Aggregate overturned by vote | Re-execution by members | Stake slashed + bond lost (`badAggregatePenalty`) |
| Update dropped by Multi-Krum | Statistical only | Reputation -1, no slashing |

## Stake locks

A member's stake cannot be withdrawn while it may still be needed for a penalty:

* a client's stake is locked until the round's challenge deadline when it submits;
* opening a dispute locks the challenger, the aggregator and every client of the
  round until the vote ends plus one day;
* assigning a backup aggregator extends the locks of all clients and the backup.

## Access control and safety

* OpenZeppelin `AccessControl` roles: `DEFAULT_ADMIN_ROLE` (governance),
  `PAUSER_ROLE`, `PROTOCOL_ROLE` on the Registry (RoundManager and
  DisputeResolver only), `DISPUTE_RESOLVER_ROLE` on the RoundManager, and
  `MINTER_ROLE` on the reward token (RoundManager only).
* All errors are custom errors with arguments; all state changes emit events.
* ETH transfers use `ReentrancyGuard` and happen after state updates.
* `setConfig` validates durations (1 s to 30 days), the norm bound (fits the
  circuit's 64-bit comparison) and a non-zero aggregator bond, and only runs
  between rounds.
* The verifier is called with a fixed gas budget (`VERIFY_GAS_LIMIT` =
  500,000) inside `try/catch`. A proof with points off the curve makes the
  pairing precompile consume all the gas it receives; the budget caps that
  cost, and a reverting verifier counts as an invalid proof. Because EIP-150
  forwards at most 63/64 of the remaining gas, `submitUpdate` first checks
  that enough gas is left and otherwise reverts with `InsufficientGas`, so an
  honest client whose transaction is short of gas is never slashed.
* A member slashed below the minimum stake is no longer eligible: it cannot
  submit, aggregate, challenge or vote until it tops up its stake.

## Why the public signals come from the contract

`submitUpdate` builds the verifier input as
`[commitment, normBoundSq, roundId, uint160(msg.sender)]`.
Only the commitment comes from the caller. Because the round id and the
sender address are inside the proof, a proof cannot be replayed in a later
round or submitted by a different client, and because the commitment is
fixed before any update is revealed, a free-rider cannot copy another
client's update.
