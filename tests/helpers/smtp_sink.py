"""Minimal SMTP sink for tests: stores each message as NNN.eml in the output folder.
While the file <out>/DOWN exists, connections are refused (simulates the mail relay being down)."""
import asyncio
import itertools
import pathlib
import sys

OUT = pathlib.Path(sys.argv[2])
OUT.mkdir(parents=True, exist_ok=True)
counter = itertools.count(len(list(OUT.glob("*.eml"))) + 1)


async def handle(reader, writer):
    if (OUT / "DOWN").exists():
        writer.close()
        return
    writer.write(b"220 sink\r\n")
    await writer.drain()
    data = None
    while True:
        line = await reader.readline()
        if not line:
            break
        if data is not None:
            if line in (b".\r\n", b".\n"):
                (OUT / f"{next(counter):03d}.eml").write_bytes(b"".join(data))
                data = None
                writer.write(b"250 OK\r\n")
            else:
                data.append(line)
        else:
            cmd = line.decode(errors="replace").strip().upper()
            if cmd.startswith("DATA"):
                data = []
                writer.write(b"354 go\r\n")
            elif cmd.startswith("QUIT"):
                writer.write(b"221 bye\r\n")
                await writer.drain()
                break
            else:
                writer.write(b"250 OK\r\n")
        await writer.drain()
    writer.close()


async def main():
    server = await asyncio.start_server(handle, "127.0.0.1", int(sys.argv[1]))
    async with server:
        await server.serve_forever()

asyncio.run(main())
