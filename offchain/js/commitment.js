// Computes ZK-FedChain update commitments exactly as circuits/norm_bound.circom does.
//
// Used by the aggregator and challengers to check that a revealed update file
// matches the commitment the client proved on-chain, and by tests to compare
// with the circuit's own output.
//
//   echo '{"items":[{"delta":[3,-5],"salt":"7","roundId":"1","client":"0xabc..."}],"dim":1024,"pack":15}' \
//     | node offchain/js/commitment.js
//
// Output: {"commitments":["<decimal field element>", ...]}
//
// Commitment definition (must match the circuit):
//   shifted[i] = delta[i] + 2^15                (delta zero-padded to `dim`)
//   packed[j]  = sum_k shifted[j*pack + k] * 2^(16k)
//   chain[0]   = 0;  chain[j+1] = Poseidon(chain[j], packed[j])
//   commitment = Poseidon(chain[last], salt, roundId, client)
const { buildPoseidon } = require("circomlibjs");

async function main() {
  const input = JSON.parse(require("fs").readFileSync(0, "utf8"));
  const dim = Number(input.dim ?? 1024);
  const pack = Number(input.pack ?? 15);
  const poseidon = await buildPoseidon();
  const F = poseidon.F;
  const nChunks = Math.ceil(dim / pack);

  const commitments = input.items.map((item) => {
    if (item.delta.length > dim) throw new Error(`update has ${item.delta.length} values, circuit supports ${dim}`);
    const shifted = new Array(dim).fill(32768n);
    item.delta.forEach((v, i) => {
      const x = BigInt(v);
      if (x < -32768n || x > 32767n) throw new Error(`value ${x} at ${i} is outside int16`);
      shifted[i] = x + 32768n;
    });
    let chain = 0n;
    for (let j = 0; j < nChunks; j++) {
      let packed = 0n;
      for (let k = 0; k < pack && j * pack + k < dim; k++) packed += shifted[j * pack + k] << BigInt(16 * k);
      chain = F.toObject(poseidon([chain, packed]));
    }
    const client = BigInt(item.client);
    return F.toObject(poseidon([chain, BigInt(item.salt), BigInt(item.roundId), client])).toString();
  });
  process.stdout.write(JSON.stringify({ commitments }));
}

main().catch((e) => {
  console.error(e.message || e);
  process.exit(1);
});
