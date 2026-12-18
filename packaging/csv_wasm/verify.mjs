import { readFileSync } from 'node:fs';
import { createInterface } from 'node:readline';
import { createHash } from 'node:crypto';
import { strict as assert } from 'node:assert';
const module = new WebAssembly.Module(readFileSync(new URL('./reader.wasm', import.meta.url)));
assert.deepEqual(WebAssembly.Module.imports(module), []);
for await (const line of createInterface({ input: process.stdin })) {
    const {memory, input, run} = new WebAssembly.Instance(module).exports;
    const data = Buffer.from(line);
    assert(data.length <= 6 * 1024 * 1024);
    new Uint8Array(memory.buffer).set(data, input());
    const address = run(data.length);
    assert(address);
    const size = new DataView(memory.buffer).getUint32(address, true);
    assert(size <= 32 * 1024 * 1024);
    const result = JSON.parse(Buffer.from(memory.buffer, address + 4, size));
    result.request = createHash('sha256').update(data).digest('hex');
    console.log(JSON.stringify(result));
}
