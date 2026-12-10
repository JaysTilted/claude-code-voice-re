import struct, os, subprocess, sys, re

BUN_FILE = '/home/jay/rea-claude-code-voice/bun-section.bin'
OUT_DIR = '/home/jay/rea-claude-code-voice/extracted-modules'

with open(BUN_FILE, 'rb') as f:
    data = f.read()
sz = len(data)
print(f"File size: {sz} (0x{sz:x})")

# Scan the last 32KB for module table entries
marker = bytes([0x05, 0x00, 0x01])
scan_start = max(0, sz - 32768)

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
    
    if path_offset < sz and 5 < path_len < 500 and data_offset < sz and 0 < size < 50_000_000:
        entries.append({
            'marker_off': idx,
            'path_offset': path_offset,
            'path_len': path_len,
            'data_offset': data_offset,
            'size': size
        })
    pos = idx + 1

print(f"Found {len(entries)} entries")

# Also scan for 0a 00 01 markers (some entries use this instead)
marker2 = bytes([0x0a, 0x00, 0x01])
pos = scan_start
seen_markers = {e['marker_off'] for e in entries}
while pos < sz - 20:
    idx = data.find(marker2, pos, sz - 20)
    if idx == -1:
        break
    if idx not in seen_markers:
        field_start = idx + 3
        if field_start + 16 > sz:
            break
        path_offset, path_len, data_offset, size = struct.unpack_from('<IIII', data, field_start)
        if path_offset < sz and 5 < path_len < 500 and data_offset < sz and 0 < size < 50_000_000:
            entries.append({
                'marker_off': idx,
                'path_offset': path_offset,
                'path_len': path_len,
                'data_offset': data_offset,
                'size': size
            })
            seen_markers.add(idx)
    pos = idx + 1

print(f"Total entries after adding 0a 00 01 markers: {len(entries)}")

# Deduplicate by path_offset (same module may appear twice)
seen_paths = set()
unique_entries = []
for e in entries:
    if e['path_offset'] not in seen_paths:
        seen_paths.add(e['path_offset'])
        unique_entries.append(e)
entries = unique_entries
print(f"Unique entries: {len(entries)}")

# Read path strings - they are null-terminated
def read_path(data, offset, max_len=500):
    end = data.find(b'\x00', offset, offset + max_len)
    if end == -1:
        end = offset + max_len
    # Scan backwards to find start of string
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

# Zstd magic
ZSTD_MAGIC = b'\x28\xb5\x2f\xfd'

os.makedirs(OUT_DIR, exist_ok=True)

extracted = 0
errors = 0
voice_modules = []

for i, e in enumerate(entries):
    path = read_path(data, e['path_offset'])
    if not path or len(path) < 5:
        errors += 1
        continue
    
    # Clean up the path - remove /$bunfs/root/ prefix
    rel_path = path
    if rel_path.startswith('/$bunfs/root/'):
        rel_path = rel_path[len('/$bunfs/root/'):]
    
    # Create directory structure
    out_path = os.path.join(OUT_DIR, rel_path)
    os.makedirs(os.path.dirname(out_path), exist_ok=True)
    
    # Read module data
    raw_data = data[e['data_offset']:e['data_offset'] + e['size']]
    if len(raw_data) == 0:
        errors += 1
        continue
    
    # Check if data starts with header bytes followed by zstd magic
    # Pattern: some header bytes, then zstd magic
    # The header seems to be variable length, so we scan for zstd magic
    zstd_pos = raw_data.find(ZSTD_MAGIC)
    
    decompressed = None
    if zstd_pos != -1 and zstd_pos < 20:  # zstd magic should be near the start
        # Decompress from zstd magic position
        zstd_data = raw_data[zstd_pos:]
        try:
            result = subprocess.run(['zstd', '-d', '--stdout'], 
                                  input=zstd_data, capture_output=True, timeout=30)
            if result.returncode == 0 and len(result.stdout) > 0:
                decompressed = result.stdout
            else:
                # Try with different flags
                result = subprocess.run(['unzstd', '--stdout'], 
                                      input=zstd_data, capture_output=True, timeout=30)
                if result.returncode == 0 and len(result.stdout) > 0:
                    decompressed = result.stdout
        except Exception as ex:
            pass
    
    # Write the file
    if decompressed:
        with open(out_path, 'wb') as f:
            f.write(decompressed)
        extracted += 1
    else:
        # Write raw data (skip header bytes if present)
        # The header seems to be before the actual content
        # For non-zstd data, the raw bytes are the content
        with open(out_path, 'wb') as f:
            f.write(raw_data)
        extracted += 1
    
    # Track voice-related modules
    path_lower = path.lower()
    if any(kw in path_lower for kw in ['voice', 'audio', 'whisper', 'speech', 'opus', 'dictation', 'microphone', 'transcri']):
        voice_modules.append((path, out_path, e['size']))

print(f"\nExtracted: {extracted}, Errors: {errors}")
print(f"\n=== Voice-related modules ({len(voice_modules)}) ===")
for path, out_path, size in voice_modules:
    print(f"  {path} ({size} bytes) -> {out_path}")

# List all extracted files
print(f"\n=== All extracted files ===")
for root, dirs, files in os.walk(OUT_DIR):
    for f in sorted(files):
        fpath = os.path.join(root, f)
        rel = os.path.relpath(fpath, OUT_DIR)
        size = os.path.getsize(fpath)
        print(f"  {rel} ({size} bytes)")