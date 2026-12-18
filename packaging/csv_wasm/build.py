"""Build the offline parser. Use a fixed Rust target, lockfile and memory ceiling."""
from hashlib import sha256
import os
from pathlib import Path
import subprocess
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
from incake_connectors import check

def build():
    # The pattern always comes from the reviewed bundled reader, never a mapping.
    rules = ['pub fn pattern(style: &str) -> Option<(&\'static str, u8)> {', '    match style {']
    for name, pattern in sorted(check.DATES.items()):
        rules.append(f'        "{name}" => Some((r"(?i){pattern.pattern}", {check.date_protocol(name)})),')
    rules += ['        _ => None,', '    }', '}', '']
    target = Path(os.environ.get('CARGO_TARGET_DIR', HERE / 'target')).resolve()
    target.mkdir(parents=True, exist_ok=True)
    source = target / 'dates.rs'
    source.write_text('\n'.join(rules))
    cargo = Path(os.environ.get('CARGO_HOME', Path.home() / '.cargo')).resolve()
    flags = ['-C', 'link-arg=--max-memory=134217728', '-C', 'link-arg=-zstack-size=1048576',
             f'--remap-path-prefix={cargo}=/cargo',
             f"--remap-path-prefix={os.environ.get('CARGO_HOME', cargo)}=/cargo", f'--remap-path-prefix={target}=/target',
             f'--remap-path-prefix={HERE}=/reader']
    env = dict(os.environ, CARGO_TARGET_DIR=str(target), INCAKE_DATES=str(source),
               CARGO_ENCODED_RUSTFLAGS='\x1f'.join(flags))
    subprocess.run(['cargo', 'build', '--locked', '--release', '--target', 'wasm32-unknown-unknown'],
                   check=True, cwd=HERE, env=env)
    data = (target / 'wasm32-unknown-unknown/release/incake_csv.wasm').read_bytes()
    out = HERE / 'reader.wasm'
    out.write_bytes(data)
    print(sha256(data).hexdigest(), len(data))

if __name__ == '__main__':
    build()
