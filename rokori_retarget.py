#!/usr/bin/env python3
"""Retarget a rustudio source tree from roblox.com to rokori.com and make
relative asset-delivery locations absolute. Run from the repo root.
Fails loudly (non-zero exit) if an expected anchor is missing."""
import os
import sys

OLD, NEW = b"roblox.com", b"rokori.com"
ACC = "crates/rustudio-account/src/"


def read(p):
    with open(p, "r", encoding="utf-8") as f:
        return f.read()


def write(p, s):
    with open(p, "w", encoding="utf-8", newline="") as f:
        f.write(s)


def replace_once(path, old, new, count=1):
    s = read(path)
    if s.count(old) != count:
        sys.exit(f"anchor mismatch in {path}: expected {count}, found {s.count(old)}\n---\n{old}")
    write(path, s.replace(old, new))


# 1. relative-location fix (before the host swap, so its constant is swapped too)
HELPER = '''
/// Host that a relative asset `location` (`/v1/asset/?id=N`) belongs to.
/// Rokori's asset delivery answers with a path instead of a CDN URL.
pub const ASSET_DELIVERY_BASE: &str = "https://assetdelivery.roblox.com";

/// Makes an asset-delivery `location` an absolute URL: absolute URLs pass
/// through, a path gets `ASSET_DELIVERY_BASE` in front.
pub fn absolute_asset_location(location: &str) -> String {
    if location.starts_with("http://") || location.starts_with("https://") {
        location.to_string()
    } else if let Some(rest) = location.strip_prefix('/') {
        format!("{ASSET_DELIVERY_BASE}/{rest}")
    } else {
        format!("{ASSET_DELIVERY_BASE}/{location}")
    }
}
'''
V1 = 'pub const PUBLIC_ASSET_V1_URL: &str = "https://assetdelivery.roblox.com/v1/asset/";\n'
replace_once(ACC + "api.rs", V1, V1 + HELPER)
replace_once(
    ACC + "api.rs",
    "fn download_location(a: &ureq::Agent, asset_id: u64, location: &str) -> std::result::Result<Vec<u8>, AssetDownloadError> {\n    let mut r = a.get(location)",
    "fn download_location(a: &ureq::Agent, asset_id: u64, location: &str) -> std::result::Result<Vec<u8>, AssetDownloadError> {\n    let location = absolute_asset_location(location);\n    let mut r = a.get(&location)",
)
replace_once(
    ACC + "api.rs",
    "mod asset_tests {\n    use super::*;\n",
    '''mod asset_tests {
    use super::*;

    #[test]
    fn relative_asset_location_gets_the_asset_delivery_host() {
        assert_eq!(
            absolute_asset_location("/v1/asset/?id=2432102561"),
            format!("{ASSET_DELIVERY_BASE}/v1/asset/?id=2432102561")
        );
        assert_eq!(
            absolute_asset_location("v1/asset/?id=1"),
            format!("{ASSET_DELIVERY_BASE}/v1/asset/?id=1")
        );
    }

    #[test]
    fn absolute_asset_location_is_untouched() {
        for u in ["https://tr.rbxcdn.com/x", "http://example.com/a"] {
            assert_eq!(absolute_asset_location(u), u);
        }
    }
''',
)
replace_once(
    ACC + "session.rs",
    "        let response = self.get_bytes_response(location, false)?;\n",
    "        let location = crate::api::absolute_asset_location(location);\n        let response = self.get_bytes_response(&location, false)?;\n",
    count=2,
)
replace_once(
    ACC + "cloud.rs",
    "        Ok((number, location.to_string()))\n",
    "        Ok((number, crate::api::absolute_asset_location(location)))\n",
)

# 2. content CDN
replace_once(
    "crates/rustudio-core/src/studio_content.rs",
    'const CDN: &str = "https://setup.rbxcdn.com";',
    'const CDN: &str = "https://setup.rokori.com";',
)

# 3. host swap (same length, 10 bytes each)
assert len(OLD) == len(NEW)
total = files = 0
for top in ("crates", "src", "plugins"):
    for dp, _, fs in os.walk(top):
        for f in fs:
            if not f.endswith((".rs", ".luau", ".lua", ".toml", ".json")):
                continue
            p = os.path.join(dp, f)
            with open(p, "rb") as fh:
                d = fh.read()
            n = d.count(OLD)
            if n:
                with open(p, "wb") as fh:
                    fh.write(d.replace(OLD, NEW))
                total += n
                files += 1
print(f"rokori retarget: {total} host replacements in {files} files, relative-location fix applied")
