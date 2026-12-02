pragma circom 2.1.6;

// ZK-FedChain norm-bound circuit, instantiated for updates of up to 1,024 values
// (about 57k constraints; a 2^16 Powers of Tau file is enough).
//
// The template and the full description of what is proven are in
// norm_bound_template.circom. For larger models build another size with
//   DIM=32768 PTAU_POWER=21 npm run circuit:build
// (the DistilBERT + LoRA update in the proposal has 26,114 values).
//
// Public signals: [commitment (output), normBoundSq, roundId, client].

include "norm_bound_template.circom";

component main {public [normBoundSq, roundId, client]} = NormBound(1024, 15);
