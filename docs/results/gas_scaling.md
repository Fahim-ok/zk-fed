Gas per round as the number of clients grows (Hardhat, solc 0.8.24, optimizer on).
Real Groth16 verification adds 206,094 gas to each submitUpdate (measured with real proofs).

| Clients | submitUpdate (real proof) | revealUpdate | advancePhase (reveal end) | postAggregate | finalizeRound | openChallenge | resolve (overturn) | Whole round |
|---|---|---|---|---|---|---|---|---|
| 4 | 368,841 | 123,277 | 52,496 | 158,089 | 321,906 | 332,159 | 165,308 | 2,693,514 |
| 8 | 368,841 | 123,277 | 71,516 | 177,817 | 549,170 | 374,510 | 189,636 | 4,927,998 |
| 16 | 368,841 | 123,277 | 109,556 | 217,285 | 1,003,698 | 459,212 | 238,292 | 9,396,978 |
| 32 | 368,841 | 123,289 | 185,636 | 296,221 | 1,912,754 | 628,624 | 335,604 | 18,335,322 |
| 64 | 368,841 | 123,289 | 337,796 | 454,093 | 3,730,866 | 967,472 | 530,228 | 36,211,626 |
| 128 | 368,841 | 123,289 | 642,116 | 769,837 | 7,367,090 | 1,645,263 | 919,476 | 71,964,234 |
| 255 | 368,841 | 123,301 | 1,246,001 | 1,396,393 | 14,582,722 | 2,990,634 | 1,691,890 | 142,913,877 |

| Contract | Deployment gas |
|---|---|
| FedRewardToken | 764,539 |
| Registry | 1,198,182 |
| RoundManager | 3,989,788 |
| DisputeResolver | 1,823,326 |
| Groth16Verifier | 411,430 |
