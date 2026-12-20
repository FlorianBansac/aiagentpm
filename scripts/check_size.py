"""Check the core package size independently of indexes, fixtures and dev tools."""

import argparse
from io import BytesIO
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

ROOT = Path(__file__).resolve().parents[1]
PACKAGE = ROOT / 'aiagentpm'


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, help='Create a new Python .pyz application at this path')
    args = parser.parse_args()
    files = sorted([*PACKAGE.glob('*.py'), PACKAGE / 'schema-v1.json',
                    *(p for p in (PACKAGE / 'web').glob('*') if p.is_file())])
    raw = 0
    archive = BytesIO()
    with ZipFile(archive, 'w') as bundle:
        def add(name, content):
            # Fixed timestamps keep identical builds byte-for-byte reproducible.
            bundle.writestr(ZipInfo(name), content, compress_type=ZIP_DEFLATED, compresslevel=9)

        add('__main__.py', 'from aiagentpm.cli import main\nraise SystemExit(main())\n')
        add('LICENSE', (ROOT / 'LICENSE').read_bytes())
        for path in files:
            content = path.read_bytes()
            raw += len(content)
            add(path.relative_to(ROOT).as_posix(), content)
    compressed = archive.tell()
    print(f'Runtime files {len(files)} | source {raw:,} bytes | Python archive {compressed:,} bytes')
    if raw >= 1_000_000 or compressed >= 250_000:
        raise SystemExit('Runtime exceeds the 1 MB source or 250 kB compressed budget.')
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        with args.output.open('xb') as handle:
            handle.write(archive.getbuffer())
        print(args.output.resolve())


if __name__ == '__main__':
    main()
