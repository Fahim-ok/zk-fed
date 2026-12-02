// Generates Groth16 proofs for the norm-bound circuit with snarkjs, in one
// process for a whole batch (loading the circuit once is much faster than
// calling the snarkjs CLI per proof).
//
//   echo '{"wasm":"circuits/build/norm_bound_js/norm_bound.wasm","zkey":"circuits/build/norm_bound.zkey","inputs":[{...}]}' \
//     | node offchain/js/prove.js
//
// Output: {"results":[{"ok":true,"commitment":"<dec>","proof":{"a":[..],"b":[[..],[..]],"c":[..]},"ms":1234}
//                     | {"ok":false,"error":"..."}]}
// A witness that violates a constraint (e.g. update norm above the bound) cannot
// be proven, so that input comes back with ok=false.
const snarkjs = require("snarkjs");

async function main() {
  const req = JSON.parse(require("fs").readFileSync(0, "utf8"));
  const results = [];
  for (const input of req.inputs) {
    const t0 = Date.now();
    try {
      const { proof, publicSignals } = await snarkjs.groth16.fullProve(input, req.wasm, req.zkey);
      const calldata = await snarkjs.groth16.exportSolidityCallData(proof, publicSignals);
      const [a, b, c, pub] = JSON.parse(`[${calldata}]`);
      const toDec = (h) => BigInt(h).toString();
      results.push({
        ok: true,
        commitment: toDec(pub[0]),
        proof: { a: a.map(toDec), b: b.map((r) => r.map(toDec)), c: c.map(toDec) },
        ms: Date.now() - t0,
      });
    } catch (e) {
      results.push({ ok: false, error: String(e.message || e).split("\n")[0], ms: Date.now() - t0 });
    }
  }
  process.stdout.write(JSON.stringify({ results }));
  process.exit(0); // snarkjs keeps worker threads alive
}

main().catch((e) => {
  console.error(e);
  process.exit(1);
});
