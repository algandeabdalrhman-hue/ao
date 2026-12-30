#!/usr/bin/env python3
"""Retarget a rustudio source tree from roblox.com to rokori.com and make
relative asset-delivery locations absolute. Run from the repo root.
Fails loudly (non-zero exit) if an expected anchor is missing."""
import os
import shutil
import sys

OLD, NEW = b"roblox.com", b"rokori.com"
ACC = "crates/rustudio-account/src/"


def read(p):
    with open(p, "r", encoding="utf-8") as f:
        return f.read()


def write(p, s):
    with open(p, "w", encoding="utf-8", newline="") as f:
        f.write(s)


FAILED = []


def replace_once(path, old, new, count=1):
    """Replace `old` exactly `count` times; a miss is recorded, not fatal, so one
    run lists every anchor that moved in a newer Rustudio."""
    try:
        s = read(path)
    except OSError as e:
        FAILED.append(f"{path}: {e}")
        return
    allowed = count if isinstance(count, tuple) else (count,)
    if s.count(old) not in allowed:
        FAILED.append(f"anchor mismatch in {path}: expected {count}, found {s.count(old)}\n---\n{old}")
        return
    write(path, s.replace(old, new))


def replace_all_if_present(path, old, new):
    """Replace every occurrence; fine if this Rustudio version has none."""
    try:
        s = read(path)
    except OSError:
        return
    if old in s:
        write(path, s.replace(old, new))


def replace_if_present(path, old, new):
    """For an edit that only some Rustudio versions need."""
    try:
        s = read(path)
    except OSError:
        return
    if old in s:
        write(path, s.replace(old, new))


def drop_line(path, line):
    """Remove a line that became unused; fine if this Rustudio version lacks it."""
    try:
        s = read(path)
    except OSError:
        return
    if s.count(line) == 1:
        write(path, s.replace(line, ""))


def replace_any(path, options):
    """Apply the first (old, new) form that matches exactly once: the same edit
    in the shape different Rustudio versions have. A miss is recorded."""
    try:
        s = read(path)
    except OSError as e:
        FAILED.append(f"{path}: {e}")
        return
    for old, new in options:
        if s.count(old) == 1:
            write(path, s.replace(old, new))
            return
    FAILED.append(f"no known form of this code in {path}; the last one tried was:\n---\n{options[-1][0]}")


# 1. relative-location fix (before the host swap, so its constant is swapped too)
HELPER = '''
/// Host that a relative asset `location` (`/v1/asset/?id=N`) belongs to.
/// Rokori's asset delivery answers with a path instead of a CDN URL.
pub const ASSET_DELIVERY_BASE: &str = "https://assetdelivery.roblox.com";

/// Makes an asset-delivery `location` an absolute URL: absolute URLs pass
/// through, a path gets `ASSET_DELIVERY_BASE` in front.
/// The website host, which also serves `/asset/?id=N` downloads.
pub const WWW_BASE: &str = "https://www.roblox.com";

/// True for URLs on Rokori's own asset hosts, the only ones that get the login.
pub fn is_own_asset_host(url: &str) -> bool {
    [ASSET_DELIVERY_BASE, WWW_BASE]
        .iter()
        .any(|base| url.strip_prefix(base).is_some_and(|rest| rest.starts_with('/')))
}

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
# Rokori's asset delivery wants the login cookie on its own host (places and
# private models answer 401 without it). It is sent only there, and one
# redirect (to the CDN) is followed without it.
replace_once(
    ACC + "session.rs",
    "        let response = self.get_bytes_response(location, false)?;\n",
    "        let response = self.get_asset_response(location)?;\n",
    count=(1, 2),
)
# 0.11's single-asset download resolves a descriptor whose location may be a
# path on Rokori's asset host; give it the same login-aware download.
replace_if_present(
    ACC + "session.rs",
    "        let response = self.get_bytes_response(&location, false)?;\n        if let Some(error) = AssetDownloadError::transient_response(asset_id, \"download\", &response) {",
    "        let response = self.get_asset_response(&location)?;\n        if let Some(error) = AssetDownloadError::transient_response(asset_id, \"download\", &response) {",
)
replace_once(
    ACC + "session.rs",
    "    fn get_bytes_response(\n",
    r'''    /// Downloads an asset-delivery `location`; see `absolute_asset_location`.
    /// The login goes only to Rokori's own hosts; redirects (to its CDN) are
    /// followed by hand, without it. A refused place or private asset is asked
    /// for once more through the website's `/asset/?id=N` route.
    fn get_asset_response(&self, location: &str) -> Result<ureq::http::Response<ureq::Body>> {
        let mut url = crate::api::absolute_asset_location(location);
        let mut tried_site = false;
        let mut response = self.get_bytes_response(&url, crate::api::is_own_asset_host(&url))?;
        for _ in 0..4 {
            let status = response.status().as_u16();
            let own_host = crate::api::is_own_asset_host(&url);
            if matches!(status, 301 | 302 | 303 | 307 | 308) {
                let next = response.headers().get("location").and_then(|v| v.to_str().ok());
                let Some(next) = next else { break };
                url = crate::api::absolute_asset_location(next);
                response = self.get_bytes_response(&url, crate::api::is_own_asset_host(&url))?;
            } else if own_host && !tried_site && matches!(status, 401 | 403) {
                let prefix = format!("{}/v1/asset/", crate::api::ASSET_DELIVERY_BASE);
                let Some(query) = url.strip_prefix(&prefix) else { break };
                tried_site = true;
                url = format!("{}/asset/{query}", crate::api::WWW_BASE);
                response = self.get_bytes_response(&url, true)?;
            } else {
                break;
            }
        }
        Ok(response)
    }

    /// Like `get_asset_response`, as status and body.
    pub fn fetch_asset_bytes(&self, location: &str) -> Result<(u16, Vec<u8>)> {
        let response = self.get_asset_response(location)?;
        let status = response.status().as_u16();
        Ok((status, Self::read_bytes(response)?))
    }

    fn get_bytes_response(
''',
)
replace_once(
    ACC + "cloud.rs",
    "        Ok((number, location.to_string()))\n",
    "        Ok((number, crate::api::absolute_asset_location(location)))\n",
)

# 2. content CDN
# Rokori's installer takes its packages from https://dl.rokori.com/{version}-{package}.
replace_once(
    "crates/rustudio-core/src/studio_content.rs",
    'const CDN: &str = "https://setup.rbxcdn.com";',
    'const CDN: &str = "https://dl.rokori.com";',
)

# Rokori names its Studio packages RokoriStudioVersion<N>-<package> (see
# setup.rokori.com/files.json) instead of version-<hash>-<package>.
for old, new in [
    ('("content-textures2.zip", "content/textures")', '("content-textures.zip", "content/textures")'),
    ('("content-textures3.zip", "PlatformContent/pc/textures")', '("platformcontent-textures.zip", "PlatformContent/pc/textures")'),
    ('("content-terrain.zip", "PlatformContent/pc/terrain")', '("platformcontent-terrain.zip", "PlatformContent/pc/terrain")'),
    ('("content-platform-fonts.zip", "PlatformContent/pc/fonts")', '("platformcontent-fonts.zip", "PlatformContent/pc/fonts")'),
    ('("RobloxStudio.zip", "ReflectionMetadata.xml")', '("RobloxApp.zip", "ReflectionMetadata.xml")'),
]:
    replace_once("crates/rustudio-core/src/studio_content.rs", old, new)

replace_once(
    "crates/rustudio-core/src/studio_content.rs",
    'const VERSION_URL: &str = "https://clientsettingscdn.roblox.com/v2/client-version/WindowsStudio64";\n',
    '''#[allow(dead_code)]
const VERSION_URL: &str = "https://clientsettingscdn.roblox.com/v2/client-version/WindowsStudio64";
const FILES_URL: &str = "https://setup.roblox.com/files.json";
const VERSION_PREFIX: &str = "RokoriStudioVersion";
const VERSION_SUFFIX: &str = "-rbxPkgManifest.txt";
''',
)
replace_once(
    "crates/rustudio-core/src/studio_content.rs",
    "fn studio_version(version: &str) -> Option<&str> {",
    '''/// Highest `RokoriStudioVersion<N>` that has a package manifest in Rokori's
/// `files.json` (`{"files":[{"name":...}]}`).
#[cfg(not(target_arch = "wasm32"))]
fn newest_studio_version(files_json: &[u8]) -> Result<String, String> {
    let v: serde_json::Value = serde_json::from_slice(files_json).map_err(|e| format!("files.json: {e}"))?;
    let files = v["files"].as_array().ok_or("files.json has no files list")?;
    files
        .iter()
        .filter_map(|f| f["name"].as_str())
        .filter_map(|n| n.strip_prefix(VERSION_PREFIX)?.strip_suffix(VERSION_SUFFIX)?.parse::<u32>().ok())
        .max()
        .map(|n| format!("{VERSION_PREFIX}{n}"))
        .ok_or_else(|| "files.json lists no RokoriStudioVersion package manifest".to_string())
}

#[allow(dead_code)]
fn studio_version(version: &str) -> Option<&str> {''',
)
replace_once(
    "crates/rustudio-core/src/studio_content.rs",
    '''    let v: serde_json::Value = serde_json::from_slice(&get(&agent, VERSION_URL, None)?)
        .map_err(|e| format!("version answer: {e}"))?;
    let version = v["clientVersionUpload"]
        .as_str()
        .and_then(studio_version)
        .ok_or("version answer has no clientVersionUpload")?
        .to_string();
    progress(&format!("Studio {} ({version})", v["version"].as_str().unwrap_or("?")));
''',
    '''    let version = newest_studio_version(&get(&agent, FILES_URL, None)?)?;
    progress(&format!("Studio {version}"));
''',
)
with open("crates/rustudio-core/src/studio_content.rs", "a", encoding="utf-8", newline="") as fh:
    fh.write('''
#[cfg(all(test, not(target_arch = "wasm32")))]
mod rokori_version_tests {
    use super::{newest_studio_version, package_root};

    #[test]
    fn picks_the_highest_studio_manifest() {
        let json = br#"{"files":[{"name":"RokoriVersion900-rbxPkgManifest.txt"},{"name":"RokoriStudioVersion742-rbxPkgManifest.txt"},{"name":"RokoriStudioVersion743-rbxPkgManifest.txt"},{"name":"RokoriStudioVersion9-content-avatar.zip"}]}"#;
        assert_eq!(newest_studio_version(json).unwrap(), "RokoriStudioVersion743");
    }

    #[test]
    fn package_root_accepts_full_path_and_relative_entries() {
        let root = std::path::Path::new("/r");
        assert_eq!(package_root(root, "content/avatar", "content/avatar/x.rbxm"), root);
        assert_eq!(package_root(root, "content/avatar", "x.rbxm"), root.join("content/avatar"));
        assert_eq!(package_root(root, "content/avatar", "Content/Avatar/x.rbxm"), root);
    }

    #[test]
    fn errors_without_a_studio_manifest() {
        assert!(newest_studio_version(br#"{"files":[{"name":"Rokori.ipa"}]}"#).is_err());
        assert!(newest_studio_version(b"not json").is_err());
    }
}
''')
# Rokori's packages carry their full path inside the zip (content/avatar/...),
# Roblox's are relative to the folder they unpack into. Accept both.
SC_PATH = "crates/rustudio-core/src/studio_content.rs"
replace_once(
    SC_PATH,
    "fn write_file(root: &Path, name: &str, data: &[u8]) -> Result<(), String> {",
    r'''#[allow(dead_code)]
/// Where a package entry goes: under `root` when the entry already starts with
/// `sub/` (full-path packages), else under `root/sub` (relative packages).
fn package_root(root: &Path, sub: &str, entry: &str) -> PathBuf {
    let name = entry.replace('\\', "/").to_ascii_lowercase();
    if name.starts_with(&format!("{}/", sub.to_ascii_lowercase())) {
        root.to_path_buf()
    } else {
        root.join(sub)
    }
}

fn write_file(root: &Path, name: &str, data: &[u8]) -> Result<(), String> {''',
)
# The extraction code differs between Rustudio versions: each edit lists the
# form it takes in 0.11 first, then in 0.10.
replace_any(
    SC_PATH,
    [
        (
            '            write_file(&target_dir, &e.name, &data)\n        })?;\n        std::fs::write(&marker, b"ok")',
            '            write_file(&package_root(&stage, sub, &e.name), &e.name, &data)\n        })?;\n        std::fs::write(&marker, b"ok")',
        ),
        (
            "                write_file(&partial.join(sub), &e.name, &data)?;\n",
            "                write_file(&package_root(&partial, sub, &e.name), &e.name, &data)?;\n",
        ),
    ],
)
replace_any(
    SC_PATH,
    [
        (
            "        write_file(&base, &e.name, &data)\n    })?;\n    has_lua_package_assets(root)",
            '        write_file(&package_root(root, "ExtraContent/LuaPackages", &e.name), &e.name, &data)\n    })?;\n    has_lua_package_assets(root)',
        ),
        (
            "        write_file(&base, &e.name, &data)?;\n    }\n    has_lua_package_assets(root)",
            '        write_file(&package_root(root, "ExtraContent/LuaPackages", &e.name), &e.name, &data)?;\n    }\n    has_lua_package_assets(root)',
        ),
    ],
)
replace_any(
    SC_PATH,
    [
        (
            "            write_file(&base, &e.name, &data)\n        })?;\n    }\n    has_studio_ui_textures(root)",
            "            write_file(&package_root(root, sub, &e.name), &e.name, &data)\n        })?;\n    }\n    has_studio_ui_textures(root)",
        ),
        (
            "            write_file(&base, &e.name, &data)?;\n        }\n    }\n    has_studio_ui_textures(root)",
            "            write_file(&package_root(root, sub, &e.name), &e.name, &data)?;\n        }\n    }\n    has_studio_ui_textures(root)",
        ),
    ],
)
drop_line(SC_PATH, "        let target_dir = stage.join(sub);\n")
drop_line(SC_PATH, '    let base = root.join("ExtraContent/LuaPackages");\n')
drop_line(SC_PATH, "        let base = root.join(sub);\n")
# Rokori ships Studio's UI content as one StudioContent.zip.
replace_once(
    SC_PATH,
    '("studiocontent-textures.zip", "StudioContent/textures"),',
    '("StudioContent.zip", "StudioContent"),',
)
replace_any(
    SC_PATH,
    [
        (
            r'''    // Publish the body last so the renderer can pick up the complete cube.
    for kind in ["textures", "models"] {
        let url = format!("{CDN}/{version}-studiocontent-{kind}.zip");
        let tmp = root.join(format!(".studiocontent-{kind}-{}.zip.part", std::process::id()));
        extract_remote_zip(agent, &url, tmp, &url, false, |entry, file| {
            let Some((dir, fname)) = entry.name.split_once(['\\', '/']) else { return Ok(()) };
            if dir != "ViewSelector" || fname.is_empty() || fname.contains(['\\', '/']) {
                return Ok(());
            }
            let data = Zip::read_entry_from_file(file, entry)
                .map_err(|e| format!("{url} {}: {e}", entry.name))?;
            write_file(&root.join("StudioContent").join(kind), &entry.name, &data)
        })?;
    }
''',
            r'''    let url = format!("{CDN}/{version}-StudioContent.zip");
    let tmp = root.join(format!(".StudioContent-{}.zip.part", std::process::id()));
    extract_remote_zip(agent, &url, tmp, &url, false, |entry, file| {
        if entry.name.ends_with(['/', '\\']) {
            return Ok(());
        }
        let data = Zip::read_entry_from_file(file, entry)
            .map_err(|e| format!("{url} {}: {e}", entry.name))?;
        write_file(&package_root(root, "StudioContent", &entry.name), &entry.name, &data)
    })?;
''',
        ),
        (
            r'''    // Publish the body last so the renderer can pick up the complete cube.
    for kind in ["textures", "models"] {
        let url = format!("{CDN}/{version}-studiocontent-{kind}.zip");
        let bytes = get(agent, &url, None)?;
        let zip = Zip::parse(&bytes).map_err(|e| format!("{url}: {e}"))?;
        for entry in &zip.entries {
            let Some((dir, file)) = entry.name.split_once(['\\', '/']) else { continue };
            if dir != "ViewSelector" || file.is_empty() || file.contains(['\\', '/']) {
                continue;
            }
            let data = zip.read(&bytes, entry).map_err(|e| format!("{url} {}: {e}", entry.name))?;
            write_file(&root.join("StudioContent").join(kind), &entry.name, &data)?;
        }
    }
''',
            r'''    let url = format!("{CDN}/{version}-StudioContent.zip");
    let bytes = get(agent, &url, None)?;
    let zip = Zip::parse(&bytes).map_err(|e| format!("{url}: {e}"))?;
    for entry in &zip.entries {
        if entry.name.ends_with(['/', '\\']) {
            continue;
        }
        let data = zip.read(&bytes, entry).map_err(|e| format!("{url} {}: {e}", entry.name))?;
        write_file(&package_root(root, "StudioContent", &entry.name), &entry.name, &data)?;
    }
''',
        ),
    ],
)

# Opening a place downloaded the file without the login (a different code path
# from the other asset downloads), so Rokori answered 401. Send it the same way,
# and put the first part of the answer in the error.
replace_once(
    ACC + "cloud.rs",
    "        let (status, bytes) = self.session.fetch_bytes(&location, false)?;\n        if !(200..300).contains(&status) {\n            return Err(Error(format!(\"place {place_id}: download answered HTTP {status}\")));\n        }\n",
    r'''        let (status, bytes) = self.session.fetch_asset_bytes(&location)?;
        if !(200..300).contains(&status) {
            let answer = String::from_utf8_lossy(&bytes[..bytes.len().min(160)]).replace('\n', " ");
            return Err(Error(format!("place {place_id}: download answered HTTP {status}: {answer}")));
        }
''',
)

# Rokori's place-upload operation finishes with a revisionId but may omit
# `isPublished`. Treat a finished operation with a revision as confirmed; an
# explicit mismatch is still an error.
replace_once(
    ACC + "cloud.rs",
    r'''    if operation.pointer("/response/isPublished").and_then(Value::as_bool) != Some(published) {
        return Err(Error::new(format!(
            "Place Publishing: revision {version} did not confirm isPublished={published}"
        )));
    }
    Ok(version)
''',
    r'''    if let Some(got) = operation.pointer("/response/isPublished").and_then(Value::as_bool) {
        if got != published {
            return Err(Error::new(format!(
                "Place Publishing: revision {version} did not confirm isPublished={published} (answered {got})"
            )));
        }
    }
    Ok(version)
''',
)
replace_once(
    ACC + "cloud.rs",
    r'''            (200, r#"{"done":true,"response":{"revisionId":72}}"#, "did not confirm isPublished=true"),
''',
    "",
)

# Rokori's asset delivery answers 404 for v2/assetId on places, which blocked
# Save (it reads the newest version first) and Open. Fall back to the v1 file
# URL it uses for every other asset; the version stays unknown (0) there.
replace_once(
    ACC + "cloud.rs",
    r'''            let code = v.pointer("/errors/0/code").and_then(|c| c.as_u64()).unwrap_or(status as u64);
            let hint = match code {
''',
    r'''            let code = v.pointer("/errors/0/code").and_then(|c| c.as_u64()).unwrap_or(status as u64);
            if code == 404 {
                let query = version.filter(|v| *v > 0).map(|v| format!("&version={v}")).unwrap_or_default();
                return Ok((
                    version.unwrap_or(0),
                    format!("{}/v1/asset/?id={place_id}{query}", self.ep.assetdelivery),
                ));
            }
            let hint = match code {
''',
)

# 0 means "Rokori did not tell us the newest place version": no conflict then.
replace_once(
    ACC + "cloud.rs",
    "        if !overwrite && server != origin.version {\n",
    "        if !overwrite && server != 0 && server != origin.version {\n",
)
# Rokori's chunked place upload answers "HTTP 400: Chunk 1 was not uploaded".
# Its single-part upload works, so use it up to just under the 50 MiB form limit.
replace_once(
    ACC + "asset_upload.rs",
    "pub(crate) const MULTIPART_THRESHOLD: usize = 7_340_032;",
    "pub(crate) const MULTIPART_THRESHOLD: usize = 50_000_000;",
)

# Maps built on Roblox point at Roblox asset ids that Rokori does not have
# (asset delivery answers NotFound). Try Roblox's public copy before giving up.
# The host is split so the roblox.com -> rokori.com swap below leaves it alone.
with open("crates/rustudio-core/src/studio_content.rs", "a", encoding="utf-8", newline="") as fh:
    fh.write('''
/// Roblox's public copy of an asset, for ids Rokori's asset delivery lacks.
#[cfg(not(target_arch = "wasm32"))]
pub(crate) fn roblox_public_asset(id: u64) -> Option<Vec<u8>> {
    let url = format!("{}/v1/asset/?id={id}", concat!("https://assetdelivery.", "rob", "lox.com"));
    get(&agent(), &url, None).ok().filter(|bytes| !bytes.is_empty())
}
''')
replace_once(
    "crates/rustudio-core/src/assets.rs",
    "                    let bytes = res.map_err(|error| download_error(a.id, error))?;\n                    write_cache_file(&cache_path(a), &bytes).map_err(|e| e.to_string())?;",
    r'''                    let bytes = match res {
                        Ok(bytes) => bytes,
                        Err(error) => match crate::studio_content::roblox_public_asset(a.id) {
                            Some(bytes) => bytes,
                            None => return Err(download_error(a.id, error)),
                        },
                    };
                    write_cache_file(&cache_path(a), &bytes).map_err(|e| e.to_string())?;''',
)
replace_once(
    "crates/rustudio-core/src/assets.rs",
    "    result.map_err(|error| download_error(id, error))\n}\n",
    r'''    match result {
        Ok(bytes) => Ok(bytes),
        Err(error) => crate::studio_content::roblox_public_asset(id).ok_or_else(|| download_error(id, error)),
    }
}
''',
)

# The official Rokori app loads models and GUI images by plain id
# (/v1/asset/?id=N, with the login). When Rokori's batch lookup refuses an id,
# ask for it that way before falling back to Roblox's public copy.
replace_once(
    "crates/rustudio-core/src/assets.rs",
    "    match batch_location(&AUTH_BATCH_GATE, &AUTH_BATCHER, a, |items| d.resolve_asset_batch(items))? {\n",
    r'''    let resolved = match batch_location(&AUTH_BATCH_GATE, &AUTH_BATCHER, a, |items| d.resolve_asset_batch(items)) {
        Ok(resolved) => resolved,
        Err(error @ AssetDownloadError::Transient { .. }) => return Err(error),
        Err(error) => {
            let direct = match a.version {
                Some(v) => format!("/v1/asset/?id={}&version={v}", a.id),
                None => format!("/v1/asset/?id={}", a.id),
            };
            return CDN_DOWNLOADS.retry(|| d.download_asset_location(a.id, &direct)).map_err(|_| error);
        }
    };
    match resolved {
''',
)

# Places made on Roblox name their assets with roblox.com URLs (and the host
# swap below would make the parsers recognise only rokori.com ones, so every
# such mesh and texture became "not a local or cloud asset id"). Treat the old
# host as the new one wherever content URLs are read. The old host is written
# split so the swap leaves it alone.
AS_PATH = "crates/rustudio-core/src/assets.rs"
replace_once(
    AS_PATH,
    "pub fn asset_ref(content: &str) -> Option<AssetRef> {\n    let s = content.trim();\n",
    r'''/// Places made on Roblox name assets by roblox.com URLs; read them as Rokori's.
/// Both hosts are 10 bytes, so offsets into the result stay valid.
fn legacy_host_to_rokori(s: &str) -> String {
    s.replace(concat!("rob", "lox.com"), "rokori.com")
}

pub fn asset_ref(content: &str) -> Option<AssetRef> {
    let s = legacy_host_to_rokori(content.trim());
    let s = s.as_str();
''',
)
replace_once(
    AS_PATH,
    "    let lower = uri.trim().to_ascii_lowercase();\n    if let Some(rest) = lower.strip_prefix(\"rbxassetid://\") {",
    "    let lower = legacy_host_to_rokori(uri.trim()).to_ascii_lowercase();\n    if let Some(rest) = lower.strip_prefix(\"rbxassetid://\") {",
)
replace_once(
    AS_PATH,
    's.contains("roblox.com/asset")',
    '(s.contains("roblox.com/asset") || s.contains(concat!("rob", "lox.com/asset")))',
)
replace_once(
    AS_PATH,
    '    let host = authority.split(\':\').next().unwrap_or("").to_ascii_lowercase();\n    if host != "roblox.com"',
    '    let host = legacy_host_to_rokori(authority.split(\':\').next().unwrap_or("")).to_ascii_lowercase();\n    if host != "roblox.com"',
)
with open(AS_PATH, "a", encoding="utf-8", newline="") as fh:
    fh.write('''
#[cfg(test)]
mod rokori_legacy_url_tests {
    use super::*;

    #[test]
    fn roblox_urls_in_places_resolve_to_asset_ids() {
        for url in [
            concat!("http://www.rob", "lox.com/asset/?id=987"),
            concat!("https://www.rob", "lox.com//asset/?id=987#partcolor"),
            concat!("http://rob", "lox.com/asset/?id=987"),
            concat!("http://www.rob", "lox.com/Asset/?ID=987"),
        ] {
            assert_eq!(asset_ref(url), Some(AssetRef { id: 987, version: None }), "{url}");
        }
    }
}
''')

# Shared with Me: Rokori refuses the Team Create search (HTTP 403 "Authorization
# has been denied"), so nothing can be listed. Show an empty list, not an error.
replace_once(
    ACC + "cloud.rs",
    '            let v = self.get_json(&url, "apis.roblox.com/universes/v1/search (shared)")?;\n',
    '''            let v = match self.get_json(&url, "apis.roblox.com/universes/v1/search (shared)") {
                Ok(v) => v,
                Err(e) if page == 0 && format!("{e}").contains("HTTP 40") => break,
                Err(e) => return Err(e),
            };
''',
)

# App name on the Home Screen. The product and executable keep their names, so
# the build's own checks (Payload/Rustudio.app/Rustudio) still pass.
replace_once(
    "tools/ios/Info.plist",
    "\t<key>CFBundleDisplayName</key>\n\t<string>Rustudio</string>",
    "\t<key>CFBundleDisplayName</key>\n\t<string>Rokori Studio</string>",
)

# App icon: bundle.sh builds the icon set from assets/icons/rustudio-1024.png.
_here = os.path.dirname(os.path.abspath(__file__))
_icon = os.path.join(_here, "rokori-icon-1024.png")
if os.path.exists(_icon) and os.path.isdir("assets/icons"):
    shutil.copyfile(_icon, "assets/icons/rustudio-1024.png")
    print("rokori retarget: app icon replaced")
else:
    FAILED.append(
        f"rokori-icon-1024.png not found next to the script ({_here}); it has: {sorted(os.listdir(_here))}. "
        "Upload it to the top level of the repo."
    )

# The Shared tab calls the generic experiences search with creatorType=Team,
# which Rokori refuses (HTTP 403). Show an empty list for that tab instead.
replace_if_present(
    ACC + "cloud.rs",
    '        let v = self.get_json(&url, "apis.roblox.com/universes/v1/search")?;\n',
    '''        let v = match self.get_json(&url, "apis.roblox.com/universes/v1/search") {
            Ok(v) => v,
            Err(e) if matches!(src, ExperienceSource::Shared) && format!("{e}").contains("HTTP 40") => {
                return Ok((Vec::new(), false));
            }
            Err(e) => return Err(e),
        };
''',
)

# In-app logo (top-left corner, onboarding): the app embeds two PNGs, a 256px
# one and a 64px December one. Use Rokori's logo for both, and its name.
_here = os.path.dirname(os.path.abspath(__file__))
for _name, _target in [
    ("rokori-logo-256.png", "assets/icons/rustudio-256.png"),
    ("rokori-logo-64.png", "assets/icons/rustudio-christmas-64.png"),
]:
    _src = os.path.join(_here, _name)
    if os.path.exists(_src) and os.path.isdir("assets/icons"):
        shutil.copyfile(_src, _target)
        print(f"rokori retarget: {_target} replaced")
    else:
        FAILED.append(
            f"{_name} not found next to the script ({_here}); it has: {sorted(os.listdir(_here))}. "
            "Upload it to the top level of the repo."
        )
for _file in ("src/start_page.rs", "src/start_page/mobile.rs"):
    replace_all_if_present(_file, 'RichText::new("rustudio")', 'RichText::new("Rokori Studio")')

# The classic Oof is a fixed Roblox package; keep fetching it from Roblox's CDN.
replace_once(
    "crates/rustudio-core/src/studio_content.rs",
    'format!("{CDN}/{CLASSIC_OOF_PKG}")',
    'format!("https://setup.rbxcdn.com/{CLASSIC_OOF_PKG}")',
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
if FAILED:
    print(f"\n{len(FAILED)} edit(s) did not apply:\n", file=sys.stderr)
    for item in FAILED:
        print(item + "\n", file=sys.stderr)
    sys.exit(1)
