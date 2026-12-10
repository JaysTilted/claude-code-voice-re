import struct, os, subprocess, sys

with open('/home/jay/rea-claude-code-voice/bun-section.bin', 'rb') as f:
    data = f.read()
sz = len(data)
print(f"File size: {sz} (0x{sz:x})")

# The module table is at the end of the file.
# From hex dumps, entries have pattern: zeros -> 05 00 01 -> 4 u32 LE fields
# path_offset, path_len, data_offset, size
# Entries span ~0xc881843 to ~0xc881b93

# Let's scan the last 16KB for the marker
marker = bytes([0x05, 0x00, 0x01])
scan_start = max(0, sz - 16384)
print(f"Scanning from 0x{scan_start:x} to 0x{sz:x}")

entries = []
pos = scan_start
while pos < sz - 20:
    idx = data.find(marker, pos, sz - 20)
    if idx == -1:
        break
    field_start = idx + 3
    if field_start + 16 > sz:
        break
    path_offset, path_len, data_offset, size = struct.unpack_from('<IIII', data, field_start)
    
    # Basic validation
    if path_offset < sz and 5 < path_len < 500 and data_offset < sz and 0 < size < 50_000_000:
        entries.append({
            'marker_off': idx,
            'path_offset': path_offset,
            'path_len': path_len,
            'data_offset': data_offset,
            'size': size
        })
    pos = idx + 1

print(f"Found {len(entries)} potential entries")

# Read paths - they are null-terminated strings in the path table region
# path_offset may point to the middle of a string, so we need to find the null terminator
# and scan backwards to find the start of the actual path

def read_path(data, offset, max_len=500):
    """Read a null-terminated path string, handling the case where offset points mid-string."""
    # First, find the null terminator after offset
    end = data.find(b'\x00', offset, offset + max_len)
    if end == -1:
        end = offset + max_len
    
    # Now scan backwards from offset to find the start of this string
    # Look for the previous null terminator
    start = offset
    while start > 0 and data[start-1] != 0:
        start -= 1
        if offset - start > max_len:
            break
    
    path_bytes = data[start:end]
    try:
        return path_bytes.decode('utf-8', errors='replace')
    except:
        return repr(path_bytes[:100])

# Let's examine the first few entries in detail
print("\n=== First 10 entries ===")
for i, e in enumerate(entries[:10]):
    path = read_path(data, e['path_offset'])
    # Read first 20 bytes of data
    data_preview = data[e['data_offset']:e['data_offset']+20]
    print(f"Entry {i}: marker@0x{e['marker_off']:x}")
    print(f"  path_offset=0x{e['path_offset']:x} path_len={e['path_len']}")
    print(f"  data_offset=0x{e['data_offset']:x} size={e['size']}")
    print(f"  path: {path}")
    print(f"  data_preview: {data_preview.hex()}")
    print()

# Now let's look at the path table region to understand structure
print("\n=== Path table region around 0xc87e000 ===")
region_start = 0xc87e000
pos = region_start
for i in range(15):
    end = data.find(b'\x00', pos, pos + 300)
    if end == -1:
        break
    s = data[pos:end].decode('utf-8', errors='replace')
    if len(s) > 3:
        print(f"  0x{pos:08x}: '{s}' (len={end-pos})")
    pos = end + 1

# Let's also check what's at the very end of the file
print(f"\n=== Last 200 bytes of file ===")
print(data[-200:].hex())
print(data[-200:])