#!/usr/bin/env python3

"""
Minecraft Alpha (protocol 2) server – flat world, ALL WATER above water.
For testing: if suffocation persists, the issue is not grass.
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
GROUND_Y = 63                # not actually used for water world, but spawn Y kept
SPAWN_Y_AIR = 64             # will be water block now
SPAWN_CHUNK_RADIUS = 2
SAFE_FEET_Y = 64.0
CORRECTION_DURATION = 5.0    # seconds to force safe Y (will be inside water, but may still drown)

# ----------------------------------------------------------------------
# I/O helpers
# ----------------------------------------------------------------------
async def read_byte(reader): return (await reader.readexactly(1))[0]
async def read_short(reader): return struct.unpack('>h', await reader.readexactly(2))[0]
async def read_int(reader): return struct.unpack('>i', await reader.readexactly(4))[0]
async def read_long(reader): return struct.unpack('>q', await reader.readexactly(8))[0]
async def read_float(reader): return struct.unpack('>f', await reader.readexactly(4))[0]
async def read_double(reader): return struct.unpack('>d', await reader.readexactly(8))[0]
async def read_bool(reader): return (await read_byte(reader)) != 0
async def read_string(reader):
    length = await read_short(reader)
    if length < 0 or length > MAX_STRING_LENGTH: raise ValueError()
    if length == 0: return ""
    raw = await reader.readexactly(length)
    return raw.decode('utf-8')

def write_byte(w, v): w.write(struct.pack('B', v))
def write_short(w, v): w.write(struct.pack('>h', v))
def write_int(w, v): w.write(struct.pack('>i', v))
def write_long(w, v): w.write(struct.pack('>q', v))
def write_float(w, v): w.write(struct.pack('>f', v))
def write_double(w, v): w.write(struct.pack('>d', v))
def write_bool(w, v): write_byte(w, 1 if v else 0)
def write_string(w, v):
    encoded = v.encode('utf-8')
    if len(encoded) > MAX_STRING_LENGTH: raise ValueError()
    write_short(w, len(encoded))
    w.write(encoded)

# ----------------------------------------------------------------------
# Flat world generator – WATER ABOVE water
# ----------------------------------------------------------------------
class FlatWorld:
    def __init__(self):
        self.chunks: Dict[Tuple[int, int], bytes] = {}

    def get_chunk_data(self, cx, cz):
        key = (cx, cz)
        if key not in self.chunks:
            self.chunks[key] = self._generate_chunk(cx, cz)
        return self.chunks[key]

    def _generate_chunk(self, cx, cz):
        AIR, STONE, GRASS, DIRT, water, WATER = 0, 1, 2, 3, 8, 8
        length = CHUNK_SIZE_X * CHUNK_SIZE_Z * CHUNK_SIZE_Y  # 32768

        block_types = bytearray(length)
        metadata    = bytearray(length // 2)
        block_light = bytearray(length // 2)
        sky_light   = bytearray(length // 2)

        for i in range(len(sky_light)):
            sky_light[i] = 0xFF

        idx = 0
        for y in range(CHUNK_SIZE_Y):
            for z in range(CHUNK_SIZE_Z):
                for x in range(CHUNK_SIZE_X):
                    if y == 0:
                        block_types[idx] = water
                    else:
                        block_types[idx] = WATER   # everything else water
                    idx += 1

        uncompressed = bytes(block_types) + bytes(metadata) + bytes(block_light) + bytes(sky_light)
        return zlib.compress(uncompressed)

# ----------------------------------------------------------------------
# Player
# ----------------------------------------------------------------------
class Player:
    def __init__(self, username):
        self.username = username
        self.entity_id = 0
        self.x = 0.5
        self.y = SAFE_FEET_Y
        self.stance = self.y + 1.62
        self.z = 0.5
        self.yaw = 0.0
        self.pitch = 0.0
        self.on_ground = True
        self.sent_chunks = set()
        self._spawn_time = time.monotonic()

    def update_position(self, x, y, stance, z, yaw, pitch, on_ground):
        self.x, self.y, self.stance, self.z = x, y, stance, z
        self.yaw, self.pitch, self.on_ground = yaw, pitch, on_ground

# ----------------------------------------------------------------------
# Packet senders
# ----------------------------------------------------------------------
async def send_keep_alive(writer):
    writer.write(bytes([PACKET_KEEP_ALIVE]))
    write_int(writer, 0)
    await writer.drain()

async def send_time_update(writer, ticks):
    writer.write(bytes([PACKET_TIME_UPDATE]))
    write_long(writer, ticks)
    await writer.drain()

async def send_spawn_position(writer, x, y, z):
    writer.write(bytes([PACKET_SPAWN_POSITION]))
    write_int(writer, x)
    write_int(writer, y)
    write_int(writer, z)
    await writer.drain()

async def send_player_position_and_look(writer, player):
    writer.write(bytes([PACKET_PLAYER_POSITION_AND_LOOK]))
    write_double(writer, player.x)
    write_double(writer, player.y)
    write_double(writer, player.stance)
    write_double(writer, player.z)
    write_float(writer, player.yaw)
    write_float(writer, player.pitch)
    write_bool(writer, player.on_ground)
    await writer.drain()

async def send_pre_chunk(writer, cx, cz, mode=1):
    writer.write(bytes([PACKET_PRE_CHUNK]))
    write_int(writer, cx)
    write_int(writer, cz)
    write_bool(writer, mode == 1)
    await writer.drain()

async def send_map_chunk(writer, cx, cz, data):
    writer.write(bytes([PACKET_MAP_CHUNK]))
    write_int(writer, cx * 16)
    write_short(writer, 0)
    write_int(writer, cz * 16)
    write_byte(writer, CHUNK_SIZE_X - 1)
    write_byte(writer, CHUNK_SIZE_Y - 1)
    write_byte(writer, CHUNK_SIZE_Z - 1)
    write_int(writer, len(data))
    writer.write(data)
    await writer.drain()

async def send_chunk(writer, cx, cz, data):
    await send_pre_chunk(writer, cx, cz, 1)
    await send_map_chunk(writer, cx, cz, data)

# ----------------------------------------------------------------------
# Client handler
# ----------------------------------------------------------------------
async def handle_client(reader, writer):
    addr = writer.get_extra_info('peername')
    print(f"[+] Connection from {addr}")
    world = FlatWorld()
    player = None

    try:
        # ---- Handshake ----
        if await read_byte(reader) != PACKET_HANDSHAKE: return
        username = await read_string(reader)
        print(f"    Handshake from '{username}'")
        writer.write(bytes([PACKET_HANDSHAKE]))
        write_string(writer, "-")
        await writer.drain()

        # ---- Login ----
        if await read_byte(reader) != PACKET_LOGIN: return
        proto = await read_int(reader)
        print(f"    Protocol version: {proto}")

        player = Player(username)

        # ---- Login success ----
        writer.write(bytes([PACKET_LOGIN]))
        write_int(writer, player.entity_id)
        write_long(writer, 0)
        write_byte(writer, 0)
        await writer.drain()

        # ---- Spawn point: same Y=64 (now water) ----
        await send_spawn_position(writer, 0, SPAWN_Y_AIR, 0)

        # ---- Time update ----
        await send_time_update(writer, 0)

        # ---- Send spawn chunks (all water) ----
        print("    Sending water world chunks...")
        for dx in range(-SPAWN_CHUNK_RADIUS, SPAWN_CHUNK_RADIUS + 1):
            for dz in range(-SPAWN_CHUNK_RADIUS, SPAWN_CHUNK_RADIUS + 1):
                cx, cz = dx, dz
                key = (cx, cz)
                if key not in player.sent_chunks:
                    data = world.get_chunk_data(cx, cz)
                    await send_chunk(writer, cx, cz, data)
                    player.sent_chunks.add(key)
        print("    Chunks sent")

        # ---- Place player safely (forced correction for 5s) ----
        await send_player_position_and_look(writer, player)
        writer.write(bytes([PACKET_CHAT]))
        write_string(writer, "§aWater world – if you still suffocate, it's not grass.")
        await writer.drain()

        # ---- Game loop ----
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
                # Force safe Y for first 5 seconds
                if now - player._spawn_time < CORRECTION_DURATION:
                    if player.y < SAFE_FEET_Y:
                        player.y = SAFE_FEET_Y
                        player.stance = player.y + 1.62
                        player.on_ground = True
                        await send_player_position_and_look(writer, player)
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

                elif packet_id == 0x0B:          # Player Position
                    x = await read_double(reader)
                    y = await read_double(reader)
                    stance = await read_double(reader)
                    z = await read_double(reader)
                    on_ground = await read_bool(reader)
                    player.update_position(x, y, stance, z, player.yaw, player.pitch, on_ground)

                elif packet_id == 0x0C:          # Player Look
                    yaw = await read_float(reader)
                    pitch = await read_float(reader)
                    on_ground = await read_bool(reader)
                    player.update_position(player.x, player.y, player.stance,
                                           player.z, yaw, pitch, on_ground)

                elif packet_id == 0x0D:          # Player Position and Look
                    x = await read_double(reader)
                    y = await read_double(reader)
                    stance = await read_double(reader)
                    z = await read_double(reader)
                    yaw = await read_float(reader)
                    pitch = await read_float(reader)
                    on_ground = await read_bool(reader)
                    player.update_position(x, y, stance, z, yaw, pitch, on_ground)

                else:
                    pass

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
# Main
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