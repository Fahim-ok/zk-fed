#!/usr/bin/env bash
# Builds the norm-bound circuit, runs a development trusted setup, and exports
# the Solidity verifier to contracts/verifier/Groth16Verifier.sol.
#
#   npm run circuit:build                    # uses `circom` from PATH
#   CIRCOM="npx circom2" npm run circuit:build   # WebAssembly build of circom
#   DIM=32768 PTAU_POWER=21 npm run circuit:build  # larger updates (e.g. DistilBERT + LoRA)
#
# With a custom DIM, also set FED_CIRCUIT_DIM to the same value for the Python nodes.
#
# The locally generated Powers of Tau is for development only. For a shared
# deployment, download a public ceremony file instead, e.g.
#   powersOfTau28_hez_final_16.ptau  (supports up to 2^16 constraints)
# and place it at circuits/build/pot_final.ptau before running this script.
set -euo pipefail
cd "$(dirname "$0")/.."

BUILD=circuits/build
PTAU_POWER=${PTAU_POWER:-16}   # 2^16 = 65,536 constraints; D=1024 uses ~57k
DIM=${DIM:-1024}
CIRCOM=${CIRCOM:-circom}
SNARKJS="npx snarkjs"

mkdir -p "$BUILD" contracts/verifier

echo "==> Compiling circuit (DIM=$DIM)"
if [ "$DIM" = "1024" ]; then
  $CIRCOM circuits/norm_bound.circom --r1cs --wasm --sym -o "$BUILD"
else
  # Instantiate the template at another size; outputs keep the norm_bound.* names.
  mkdir -p "$BUILD/src"
  printf 'pragma circom 2.1.6;\ninclude "../../norm_bound_template.circom";\ncomponent main {public [normBoundSq, roundId, client]} = NormBound(%s, 15);\n' "$DIM" > "$BUILD/src/norm_bound.circom"
  $CIRCOM "$BUILD/src/norm_bound.circom" --r1cs --wasm --sym -o "$BUILD"
fi

if [ ! -f "$BUILD/pot_final.ptau" ]; then
  echo "==> Phase 1: Powers of Tau (development only)"
  $SNARKJS powersoftau new bn128 "$PTAU_POWER" "$BUILD/pot_0000.ptau"
  $SNARKJS powersoftau contribute "$BUILD/pot_0000.ptau" "$BUILD/pot_0001.ptau" --name="dev" -e="$(date +%s%N)"
  $SNARKJS powersoftau prepare phase2 "$BUILD/pot_0001.ptau" "$BUILD/pot_final.ptau"
fi

echo "==> Phase 2: circuit-specific setup"
$SNARKJS groth16 setup "$BUILD/norm_bound.r1cs" "$BUILD/pot_final.ptau" "$BUILD/norm_bound_0000.zkey"
$SNARKJS zkey contribute "$BUILD/norm_bound_0000.zkey" "$BUILD/norm_bound.zkey" --name="group30" -e="$(date +%s%N)"
$SNARKJS zkey export verificationkey "$BUILD/norm_bound.zkey" "$BUILD/verification_key.json"

echo "==> Exporting Solidity verifier"
$SNARKJS zkey export solidityverifier "$BUILD/norm_bound.zkey" contracts/verifier/Groth16Verifier.sol
echo "Done: contracts/verifier/Groth16Verifier.sol (run 'npx hardhat compile' next)"
