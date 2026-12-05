use std::fs::{create_dir_all, OpenOptions};
use std::io::{Read, Write};
use std::net::{SocketAddr, TcpStream};
use std::path::{Path, PathBuf};
use std::process::{Child, Command, Stdio};
use std::sync::Mutex;
use std::time::Duration;
use tauri::Manager;

#[cfg(target_os = "windows")]
use std::os::windows::process::CommandExt;

#[cfg(target_os = "windows")]
const CREATE_NO_WINDOW: u32 = 0x0800_0000;

const BACKEND_HOST: &str = "127.0.0.1";
const BACKEND_PORT: u16 = 8760;

struct BackendProcess(Mutex<Option<Child>>);

impl BackendProcess {
  fn shutdown(&self) {
    if let Ok(mut guard) = self.0.lock() {
      if let Some(mut child) = guard.take() {
        log::info!("Stopping managed LLM-Konnect backend (pid={})", child.id());
        let _ = child.kill();
        let _ = child.wait();
      }
    }
  }
}

fn is_backend_healthy() -> bool {
  let addr: SocketAddr = match format!("{}:{}", BACKEND_HOST, BACKEND_PORT).parse() {
    Ok(a) => a,
    Err(_) => return false,
  };
  let mut stream = match TcpStream::connect_timeout(&addr, Duration::from_millis(350)) {
    Ok(s) => s,
    Err(_) => return false,
  };
  let _ = stream.set_read_timeout(Some(Duration::from_millis(500)));
  let _ = stream.set_write_timeout(Some(Duration::from_millis(500)));
  let req = b"GET /api/health HTTP/1.0\r\nHost: 127.0.0.1\r\nConnection: close\r\n\r\n";
  if stream.write_all(req).is_err() {
    return false;
  }
  let mut buf = [0u8; 512];
  match stream.read(&mut buf) {
    Ok(n) if n > 0 => {
      let text = String::from_utf8_lossy(&buf[..n]);
      text.contains("200 OK") && text.contains("\"ok\"")
    }
    _ => false,
  }
}

fn is_backend_dir(dir: &Path) -> bool {
  dir.join("app").join("main.py").is_file()
}

fn is_project_root(dir: &Path) -> bool {
  is_backend_dir(&dir.join("backend"))
}

fn is_dir_writable(dir: &Path) -> bool {
  if create_dir_all(dir).is_err() {
    return false;
  }
  let probe = dir.join(".konnect_write_probe");
  match OpenOptions::new().create(true).write(true).truncate(true).open(&probe) {
    Ok(_) => {
      let _ = std::fs::remove_file(&probe);
      true
    }
    Err(_) => false,
  }
}

fn find_sidecar_executable(resource_dir: Option<&Path>) -> Option<PathBuf> {
  #[cfg(target_os = "windows")]
  let bin_names = [
    "konnect-backend.exe",
    "konnect-backend-x86_64-pc-windows-msvc.exe",
  ];
  #[cfg(not(target_os = "windows"))]
  let bin_names = ["konnect-backend"];

  if let Ok(explicit) = std::env::var("LLM_KONNECT_BACKEND_BIN") {
    let p = PathBuf::from(explicit);
    if p.is_file() {
      return Some(p);
    }
  }

  let mut search_dirs: Vec<PathBuf> = Vec::new();
  if let Ok(exe) = std::env::current_exe() {
    if let Some(parent) = exe.parent() {
      search_dirs.push(parent.to_path_buf());
      search_dirs.push(parent.join("binaries"));
    }
  }
  if let Some(res) = resource_dir {
    search_dirs.push(res.to_path_buf());
    search_dirs.push(res.join("binaries"));
  }

  for dir in search_dirs {
    for name in &bin_names {
      let cand = dir.join(name);
      if cand.is_file() {
        return Some(cand);
      }
    }
  }
  None
}

/// Resolves `(project_or_bundle_root, backend_working_dir)` from either:
/// 1. `LLM_KONNECT_ROOT` env override
/// 2. Bundled Tauri `resource_dir` (standalone `.msi` / `.exe` installation)
/// 3. Portable / repository tree walking upward from `current_exe()` or `current_dir()`
fn resolve_backend_layout(resource_dir: Option<&Path>) -> Option<(PathBuf, PathBuf)> {
  if let Ok(env_root) = std::env::var("LLM_KONNECT_ROOT") {
    let p = PathBuf::from(env_root);
    if is_project_root(&p) {
      return Some((p.clone(), p.join("backend")));
    }
    if is_backend_dir(&p) {
      return Some((p.clone(), p));
    }
  }

  if let Some(res) = resource_dir {
    if is_project_root(res) {
      return Some((res.to_path_buf(), res.join("backend")));
    }
    let up_bundled = res.join("_up_").join("_up_");
    if is_project_root(&up_bundled) {
      return Some((up_bundled.clone(), up_bundled.join("backend")));
    }
    if is_backend_dir(&res.join("backend")) {
      return Some((res.to_path_buf(), res.join("backend")));
    }
    if is_backend_dir(res) {
      return Some((res.to_path_buf(), res.to_path_buf()));
    }
  }

  let mut seeds: Vec<PathBuf> = Vec::new();
  if let Ok(exe) = std::env::current_exe() {
    if let Some(parent) = exe.parent() {
      seeds.push(parent.to_path_buf());
    }
  }
  if let Ok(cwd) = std::env::current_dir() {
    seeds.push(cwd);
  }

  for seed in seeds {
    let mut cur: Option<&Path> = Some(seed.as_path());
    while let Some(dir) = cur {
      if is_project_root(dir) {
        return Some((dir.to_path_buf(), dir.join("backend")));
      }
      cur = dir.parent();
    }
  }
  None
}

fn python_has_backend_deps(python_cmd: &str) -> bool {
  let mut cmd = Command::new(python_cmd);
  cmd
    .args(["-c", "import fastapi, uvicorn"])
    .stdin(Stdio::null())
    .stdout(Stdio::null())
    .stderr(Stdio::null());
  #[cfg(target_os = "windows")]
  {
    cmd.creation_flags(CREATE_NO_WINDOW);
  }
  matches!(cmd.status(), Ok(status) if status.success())
}

fn find_python_executable(root: &Path, resource_dir: Option<&Path>, app_local_data: Option<&Path>) -> Option<String> {
  let mut candidates: Vec<String> = Vec::new();
  if let Ok(explicit) = std::env::var("LLM_KONNECT_PYTHON") {
    if !explicit.trim().is_empty() {
      candidates.push(explicit);
    }
  }

  #[cfg(target_os = "windows")]
  let rel_paths = [
    "python/python.exe",
    "runtime/python/python.exe",
    "backend/venv/Scripts/python.exe",
    "venv/Scripts/python.exe",
    ".venv-tests/Scripts/python.exe",
    ".test-python313/python.exe",
  ];
  #[cfg(not(target_os = "windows"))]
  let rel_paths = [
    "python/bin/python3",
    "runtime/python/bin/python3",
    "backend/venv/bin/python",
    "venv/bin/python",
    ".venv-tests/bin/python",
  ];

  let mut roots: Vec<&Path> = vec![root];
  if let Some(res) = resource_dir {
    roots.push(res);
  }
  if let Some(local_data) = app_local_data {
    roots.push(local_data);
  }

  for base in roots {
    for rel in &rel_paths {
      let p = base.join(rel);
      if p.is_file() {
        candidates.push(p.to_string_lossy().into_owned());
      }
    }
  }

  candidates.push("python".to_string());
  #[cfg(not(target_os = "windows"))]
  candidates.push("python3".to_string());

  for cand in candidates {
    if python_has_backend_deps(&cand) {
      return Some(cand);
    }
  }
  None
}

fn resolve_writable_data_root(root: &Path, app_local_data: Option<&Path>) -> PathBuf {
  let default_data = root.join("data");
  if is_dir_writable(&default_data) {
    return default_data;
  }
  if let Some(local) = app_local_data {
    let fallback = local.join("data");
    let _ = create_dir_all(&fallback);
    return fallback;
  }
  std::env::temp_dir().join("llm-konnect-data")
}

fn spawn_backend_if_needed(resource_dir: Option<&Path>, app_local_data: Option<&Path>) -> Option<Child> {
  if is_backend_healthy() {
    log::info!(
      "LLM-Konnect backend is already healthy on {}:{}; reusing existing instance.",
      BACKEND_HOST,
      BACKEND_PORT
    );
    return None;
  }

  // 1. Prefer self-contained compiled backend sidecar if packaged
  if let Some(sidecar) = find_sidecar_executable(resource_dir) {
    let fallback_root = sidecar.parent().unwrap_or_else(|| Path::new("."));
    let data_root = resolve_writable_data_root(fallback_root, app_local_data);
    let log_dir = data_root.join("logs");
    let _ = create_dir_all(&log_dir);
    let stdout_cfg = OpenOptions::new()
      .create(true)
      .append(true)
      .open(log_dir.join("backend.log"))
      .map(Stdio::from)
      .unwrap_or_else(|_| Stdio::null());
    let stderr_cfg = OpenOptions::new()
      .create(true)
      .append(true)
      .open(log_dir.join("backend-error.log"))
      .map(Stdio::from)
      .unwrap_or_else(|_| Stdio::null());

    let mut cmd = Command::new(&sidecar);
    cmd
      .args(["--host", BACKEND_HOST, "--port", &BACKEND_PORT.to_string()])
      .env("KONNECT_STORAGE_DIR", data_root.join("storage"))
      .env("KONNECT_CHROMA_DIR", data_root.join("chroma"))
      .env("KONNECT_REPORTS_DIR", data_root.join("reports"))
      .env("KONNECT_VAULT_KEY_PATH", data_root.join(".vault_key"))
      .stdin(Stdio::null())
      .stdout(stdout_cfg)
      .stderr(stderr_cfg);
    #[cfg(target_os = "windows")]
    {
      cmd.creation_flags(CREATE_NO_WINDOW);
    }
    if let Ok(child) = cmd.spawn() {
      log::info!("Spawned compiled LLM-Konnect backend sidecar (pid={})", child.id());
      return Some(child);
    }
  }

  // 2. Bundled Tauri resources or repo-local Python FastAPI backend
  let (root, backend_dir) = match resolve_backend_layout(resource_dir) {
    Some(pair) => pair,
    None => {
      log::warn!("Could not locate LLM-Konnect backend (app/main.py); skipping auto-start.");
      return None;
    }
  };

  let python = match find_python_executable(&root, resource_dir, app_local_data) {
    Some(p) => p,
    None => {
      log::warn!("No Python runtime with FastAPI/Uvicorn found; backend must be started manually.");
      return None;
    }
  };

  let data_root = resolve_writable_data_root(&root, app_local_data);
  let log_dir = data_root.join("logs");
  let _ = create_dir_all(&log_dir);
  let stdout_cfg = OpenOptions::new()
    .create(true)
    .append(true)
    .open(log_dir.join("backend.log"))
    .map(Stdio::from)
    .unwrap_or_else(|_| Stdio::null());
  let stderr_cfg = OpenOptions::new()
    .create(true)
    .append(true)
    .open(log_dir.join("backend-error.log"))
    .map(Stdio::from)
    .unwrap_or_else(|_| Stdio::null());

  let mut cmd = Command::new(&python);
  cmd
    .args([
      "-m",
      "uvicorn",
      "app.main:app",
      "--host",
      BACKEND_HOST,
      "--port",
      &BACKEND_PORT.to_string(),
    ])
    .current_dir(&backend_dir)
    .stdin(Stdio::null())
    .stdout(stdout_cfg)
    .stderr(stderr_cfg);

  // If installed in read-only Program Files, redirect writable state cleanly to AppLocalData
  if data_root != root.join("data") {
    cmd
      .env("KONNECT_STORAGE_DIR", data_root.join("storage"))
      .env("KONNECT_CHROMA_DIR", data_root.join("chroma"))
      .env("KONNECT_REPORTS_DIR", data_root.join("reports"))
      .env("KONNECT_VAULT_KEY_PATH", data_root.join(".vault_key"));
  }

  #[cfg(target_os = "windows")]
  {
    cmd.creation_flags(CREATE_NO_WINDOW);
  }

  match cmd.spawn() {
    Ok(child) => {
      log::info!(
        "Spawned managed LLM-Konnect backend (pid={}) using {}",
        child.id(),
        python
      );
      Some(child)
    }
    Err(err) => {
      log::error!("Failed to spawn LLM-Konnect backend: {}", err);
      None
    }
  }
}

#[cfg_attr(mobile, tauri::mobile_entry_point)]
pub fn run() {
  let app = tauri::Builder::default()
    .manage(BackendProcess(Mutex::new(None)))
    .setup(|app| {
      if cfg!(debug_assertions) {
        app.handle().plugin(
          tauri_plugin_log::Builder::default()
            .level(log::LevelFilter::Info)
            .build(),
        )?;
      }
      let res_dir = app.path().resource_dir().ok();
      let local_data_dir = app.path().app_local_data_dir().ok();
      if let Some(child) = spawn_backend_if_needed(res_dir.as_deref(), local_data_dir.as_deref()) {
        let state = app.state::<BackendProcess>();
        if let Ok(mut guard) = state.0.lock() {
          *guard = Some(child);
        };
      }
      Ok(())
    })
    .build(tauri::generate_context!())
    .expect("error while building tauri application");

  app.run(|app_handle, event| {
    if let tauri::RunEvent::Exit = event {
      let state = app_handle.state::<BackendProcess>();
      state.shutdown();
    }
  });
}
