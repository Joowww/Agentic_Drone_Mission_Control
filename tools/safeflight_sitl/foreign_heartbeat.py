"""Send ONE MAVLink v1 GCS HEARTBEAT (sysid 250, MAV_TYPE_GCS, autopilot INVALID) to host:port. Test traffic only:
it is not an autopilot and carries no command. Used to prove that a non-local sender revokes a SITL session."""
import socket
import struct
import sys


def x25(data: bytes) -> int:
    crc = 0xFFFF
    for b in data:
        tmp = b ^ (crc & 0xFF)
        tmp = (tmp ^ (tmp << 4)) & 0xFF
        crc = ((crc >> 8) ^ (tmp << 8) ^ (tmp << 3) ^ (tmp >> 4)) & 0xFFFF
    return crc


def heartbeat(sysid=250, compid=190, seq=0) -> bytes:
    payload = struct.pack("<IBBBBB", 0, 6, 8, 0, 0, 3)      # custom_mode, type GCS, autopilot INVALID, base, status, version
    header = struct.pack("<BBBBB", len(payload), seq, sysid, compid, 0)   # msgid 0 HEARTBEAT
    crc = x25(header + payload + bytes([50]))                  # CRC_EXTRA of HEARTBEAT
    return b"\xfe" + header + payload + struct.pack("<H", crc)


if __name__ == "__main__":
    host, port = sys.argv[1], int(sys.argv[2])
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    for i in range(3):
        s.sendto(heartbeat(seq=i), (host, port))
    print(f"sent 3 GCS heartbeats from this host to {host}:{port}")
