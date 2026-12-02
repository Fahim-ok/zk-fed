// solidity-coverage settings: the snarkjs-generated verifiers are assembly
// produced by a tool, not project code, so they are left out of the report.
module.exports = {
  skipFiles: ["verifier/Groth16Verifier.sol", "test/FixtureGroth16Verifier.sol"],
};
