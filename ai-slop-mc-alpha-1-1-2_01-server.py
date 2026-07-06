#!/usr/bin/env python3
"""
Minecraft Alpha (protocol 2) server – flat world, block‑only chunk format.
"""

import asyncio
import struct
import zlib
import time
from typing import Dict, Tuple

SERVER_VERSION = "Alpha (protocol 2)"
MAX_STRING_LENGTH = 32767

# Packet IDs
PACKET_KEEP_ALIVE = 0x00
PACKET_LOGIN = 0x01
PACKET_HANDSHAKE = 0x02
PACKET_CHAT = 0x03
PACKET_TIME_UPDATE = 0x04
PACKET_SPAWN_POSITION = 0x06
PACKET_PLAYER_POSITION_AND_LOOK = 0x0D
PACKET_PRE_CHUNK = 0x32
PACKET_MAP_CHUNK = 0x33
PACKET_DISCONNECT = 0xFF

# World
CHUNK_SIZE_X = 16
CHUNK_SIZE_Y = 128
CHUNK_SIZE_Z = 16
GROUND_Y = 63
SPAWN_CHUNK_RADIUS = 2

# ----------------------------------------------------------------------
# I/O helpers (big‑endian, raw 8‑bit strings)
# ----------------------------------------------------------------------
async def read_byte(reader: asyncio.StreamReader) -> int:
    return (await reader.readexactly(1))[0]

async def read_short(reader: asyncio.StreamReader) -> int:
    return struct.unpack('>h', await reader.readexactly(2))[0]

async def read_int(reader: asyncio.StreamReader) -> int:
    return struct.unpack('>i', await reader.readexactly(4))[0]

async def read_long(reader: asyncio.StreamReader) -> int:
    return struct.unpack('>q', await reader.readexactly(8))[0]

async def read_float(reader: asyncio.StreamReader) -> float:
    return struct.unpack('>f', await reader.readexactly(4))[0]

async def read_double(reader: asyncio.StreamReader) -> float:
    return struct.unpack('>d', await reader.readexactly(8))[0]

async def read_bool(reader: asyncio.StreamReader) -> bool:
    return (await read_byte(reader)) != 0

async def read_string(reader: asyncio.StreamReader) -> str:
    length = await read_short(reader)
    if length < 0:
        raise ValueError(f"Invalid string length: {length}")
    if length == 0:
        return ""
    if length > MAX_STRING_LENGTH:
        raise ValueError("String too long")
    raw = await reader.readexactly(length)
    return raw.decode('utf-8')

def write_byte(writer: asyncio.StreamWriter, value: int) -> None:
    writer.write(struct.pack('B', value))

def write_short(writer: asyncio.StreamWriter, value: int) -> None:
    writer.write(struct.pack('>h', value))

def write_int(writer: asyncio.StreamWriter, value: int) -> None:
    writer.write(struct.pack('>i', value))

def write_long(writer: asyncio.StreamWriter, value: int) -> None:
    writer.write(struct.pack('>q', value))

def write_float(writer: asyncio.StreamWriter, value: float) -> None:
    writer.write(struct.pack('>f', value))

def write_double(writer: asyncio.StreamWriter, value: float) -> None:
    writer.write(struct.pack('>d', value))

def write_bool(writer: asyncio.StreamWriter, value: bool) -> None:
    write_byte(writer, 1 if value else 0)

def write_string(writer: asyncio.StreamWriter, value: str) -> None:
    encoded = value.encode('utf-8')
    length = len(encoded)
    if length > MAX_STRING_LENGTH:
        raise ValueError("String too long")
    write_short(writer, length)
    writer.write(encoded)

# ----------------------------------------------------------------------
# Flat world generator (block‑only, no metadata/light)
# ----------------------------------------------------------------------
class FlatWorld:
    def __init__(self):
        self.chunks: Dict[Tuple[int, int], bytes] = {}

    def get_chunk_data(self, cx: int, cz: int) -> bytes:
        key = (cx, cz)
        if key not in self.chunks:
            self.chunks[key] = self._generate_chunk(cx, cz)
        return self.chunks[key]

    def _generate_chunk(self, cx: int, cz: int) -> bytes:
        AIR, STONE, GRASS, DIRT = 0, 1, 2, 3
        # Only block IDs (16×128×16 = 32768 bytes)
        blocks = bytearray(CHUNK_SIZE_X * CHUNK_SIZE_Z * CHUNK_SIZE_Y)

        for x in range(CHUNK_SIZE_X):
            for z in range(CHUNK_SIZE_Z):
                for y in range(CHUNK_SIZE_Y):
                    idx = y + (z * CHUNK_SIZE_Y) + (x * CHUNK_SIZE_Y * CHUNK_SIZE_Z)
                    if y == 0:
                        blocks[idx] = STONE
                    elif 1 <= y <= GROUND_Y - 1:
                        blocks[idx] = DIRT
                    elif y == GROUND_Y:
                        blocks[idx] = GRASS
                    else:
                        blocks[idx] = AIR

        return zlib.compress(bytes(blocks))

# ----------------------------------------------------------------------
# Player
# ----------------------------------------------------------------------
class Player:
    def __init__(self, username: str):
        self.username = username
        self.entity_id = 0
        self.x = 0.5
        self.y = GROUND_Y + 1
        self.stance = self.y + 1.62
        self.z = 0.5
        self.yaw = 0.0
        self.pitch = 0.0
        self.on_ground = True
        self.sent_chunks = set()

    def update_position(self, x, y, stance, z, yaw, pitch, on_ground):
        self.x, self.y, self.stance, self.z = x, y, stance, z
        self.yaw, self.pitch, self.on_ground = yaw, pitch, on_ground

# ----------------------------------------------------------------------
# Packet senders
# ----------------------------------------------------------------------
async def send_keep_alive(writer: asyncio.StreamWriter):
    writer.write(bytes([PACKET_KEEP_ALIVE]))
    write_int(writer, 0)
    await writer.drain()

async def send_time_update(writer: asyncio.StreamWriter, ticks: int):
    writer.write(bytes([PACKET_TIME_UPDATE]))
    write_long(writer, ticks)
    await writer.drain()

async def send_spawn_position(writer: asyncio.StreamWriter, x: int, y: int, z: int):
    writer.write(bytes([PACKET_SPAWN_POSITION]))
    write_int(writer, x)
    write_int(writer, y)
    write_int(writer, z)
    await writer.drain()

async def send_player_position_and_look(writer: asyncio.StreamWriter, player: Player):
    writer.write(bytes([PACKET_PLAYER_POSITION_AND_LOOK]))
    write_double(writer, player.x)
    write_double(writer, player.y)
    write_double(writer, player.stance)
    write_double(writer, player.z)
    write_float(writer, player.yaw)
    write_float(writer, player.pitch)
    write_bool(writer, player.on_ground)
    await writer.drain()

async def send_map_chunk(writer: asyncio.StreamWriter, cx: int, cz: int, compressed_data: bytes):
    writer.write(bytes([PACKET_MAP_CHUNK]))
    write_int(writer, cx)
    write_short(writer, 0)                # chunk Y start (always 0)
    write_int(writer, cz)
    write_byte(writer, CHUNK_SIZE_X - 1)   # 15
    write_byte(writer, CHUNK_SIZE_Y - 1)   # 127
    write_byte(writer, CHUNK_SIZE_Z - 1)   # 15
    write_int(writer, len(compressed_data))
    writer.write(compressed_data)
    await writer.drain()

# ----------------------------------------------------------------------
# Client connection handler
# ----------------------------------------------------------------------
async def handle_client(reader: asyncio.StreamReader, writer: asyncio.StreamWriter):
    addr = writer.get_extra_info('peername')
    print(f"[+] Connection from {addr}")
    world = FlatWorld()
    player = None

    try:
        # ---- 1. Handshake ----
        packet_id = await read_byte(reader)
        if packet_id != PACKET_HANDSHAKE:
            return
        username = await read_string(reader)
        print(f"    Handshake from '{username}'")

        writer.write(bytes([PACKET_HANDSHAKE]))
        write_string(writer, "-")
        await writer.drain()

        # ---- 2. Login (protocol 2: only version) ----
        packet_id = await read_byte(reader)
        if packet_id != PACKET_LOGIN:
            return
        proto = await read_int(reader)
        print(f"    Protocol version: {proto}")

        player = Player(username)

        # ---- 3. Login success ----
        writer.write(bytes([PACKET_LOGIN]))
        write_int(writer, player.entity_id)   # 0
        write_long(writer, 0)                 # seed
        write_byte(writer, 0)                 # dimension
        await writer.drain()

        # ---- 4. World initialisation ----
        await send_spawn_position(writer, 0, GROUND_Y + 1, 0)
        await send_player_position_and_look(writer, player)
        await send_time_update(writer, 0)

        # ---- 5. Send initial spawn chunks (block‑only) ----
        print("    Sending initial chunks...")
        for dx in range(-SPAWN_CHUNK_RADIUS, SPAWN_CHUNK_RADIUS + 1):
            for dz in range(-SPAWN_CHUNK_RADIUS, SPAWN_CHUNK_RADIUS + 1):
                cx, cz = dx, dz
                key = (cx, cz)
                if key not in player.sent_chunks:
                    data = world.get_chunk_data(cx, cz)
                    await send_map_chunk(writer, cx, cz, data)
                    player.sent_chunks.add(key)
        print("    Initial chunks sent")

        # ---- 6. Game loop ----
        last_keep_alive = time.monotonic()
        keep_alive_interval = 1.0

        while True:
            try:
                pkt = await asyncio.wait_for(reader.readexactly(1), timeout=0.05)
            except asyncio.TimeoutError:
                now = time.monotonic()
                if now - last_keep_alive >= keep_alive_interval:
                    await send_keep_alive(writer)
                    last_keep_alive = now
                continue

            packet_id = pkt[0]

            try:
                if packet_id == PACKET_KEEP_ALIVE:
                    await read_int(reader)

                elif packet_id == PACKET_CHAT:
                    msg = await read_string(reader)
                    print(f"    [{player.username}] {msg}")
                    writer.write(bytes([PACKET_CHAT]))
                    write_string(writer, f"§7[Server] {msg}")
                    await writer.drain()

                elif packet_id in (0x0B, 0x0C, PACKET_PLAYER_POSITION_AND_LOOK):
                    if packet_id == 0x0B:
                        await read_double(reader); await read_double(reader)
                        await read_double(reader); await read_double(reader)
                        await read_bool(reader)
                    elif packet_id == 0x0C:
                        await read_float(reader); await read_float(reader)
                        await read_bool(reader)
                    else:  # 0x0D
                        await read_double(reader); await read_double(reader)
                        await read_double(reader); await read_double(reader)
                        await read_float(reader); await read_float(reader)
                        await read_bool(reader)

                else:
                    # Unknown packet – ignore (log and continue)
                    print(f"    Ignoring packet 0x{packet_id:02X}")

            except ValueError as e:
                print(f"    Packet error: {e}, ignoring.")

    except (asyncio.IncompleteReadError, ConnectionResetError, BrokenPipeError):
        print(f"[-] Connection lost: {addr}")
    except Exception as e:
        print(f"[!] Error: {e}")
    finally:
        try:
            writer.close()
            await writer.wait_closed()
        except:
            pass
        print(f"[-] {addr} disconnected")

# ----------------------------------------------------------------------
# Server startup
# ----------------------------------------------------------------------
async def main():
    host = '0.0.0.0'
    port = 25565
    print(f"Minecraft {SERVER_VERSION} server starting on {host}:{port}")
    server = await asyncio.start_server(handle_client, host, port)
    async with server:
        await server.serve_forever()

if __name__ == '__main__':
    asyncio.run(main())