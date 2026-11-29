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

fn uses_configured_backend() -> bool {
  option_env!("VITE_KONNECT_BACKEND_URL").is_some()
}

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

fn is_project_root(dir: &Path) -> bool {
  dir.join("backend").join("app").join("main.py").is_file()
}

fn find_project_root() -> Option<PathBuf> {
  if let Ok(env_root) = std::env::var("LLM_KONNECT_ROOT") {
    let p = PathBuf::from(env_root);
    if is_project_root(&p) {
      return Some(p);
    }
  }

  let mut seeds: Vec<PathBuf> = Vec::new();
  if let Ok(cwd) = std::env::current_dir() {
    seeds.push(cwd);
  }
  if let Ok(exe) = std::env::current_exe() {
    if let Some(parent) = exe.parent() {
      seeds.push(parent.to_path_buf());
    }
  }

  for seed in seeds {
    let mut cur: Option<&Path> = Some(seed.as_path());
    while let Some(dir) = cur {
      if is_project_root(dir) {
        return Some(dir.to_path_buf());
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

fn find_python_executable(root: &Path) -> Option<String> {
  let mut candidates: Vec<String> = Vec::new();
  if let Ok(explicit) = std::env::var("LLM_KONNECT_PYTHON") {
    if !explicit.trim().is_empty() {
      candidates.push(explicit);
    }
  }

  #[cfg(target_os = "windows")]
  let rel_paths = [
    "backend/venv/Scripts/python.exe",
    ".venv-tests/Scripts/python.exe",
    ".test-python313/python.exe",
  ];
  #[cfg(not(target_os = "windows"))]
  let rel_paths = [
    "backend/venv/bin/python",
    ".venv-tests/bin/python",
  ];

  for rel in rel_paths {
    let p = root.join(rel);
    if p.is_file() {
      candidates.push(p.to_string_lossy().into_owned());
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

fn spawn_backend_if_needed() -> Option<Child> {
  if uses_configured_backend() {
    log::info!("Using the configured local backend. Automatic backend startup is disabled.");
    return None;
  }
  if is_backend_healthy() {
    log::info!(
      "LLM-Konnect backend is already healthy on {}:{}; reusing existing instance.",
      BACKEND_HOST,
      BACKEND_PORT
    );
    return None;
  }

  let addr = SocketAddr::from(([127, 0, 0, 1], BACKEND_PORT));
  if TcpStream::connect_timeout(&addr, Duration::from_millis(350)).is_ok() {
    log::warn!("Backend port is occupied. Waiting for the existing service instead of starting a duplicate.");
    return None;
  }

  let root = match find_project_root() {
    Some(r) => r,
    None => {
      log::warn!("Could not locate LLM-Konnect project root (backend/app/main.py); skipping auto-start.");
      return None;
    }
  };

  let python = match find_python_executable(&root) {
    Some(p) => p,
    None => {
      log::warn!("No Python runtime with FastAPI/Uvicorn found; backend must be started manually.");
      return None;
    }
  };

  let log_dir = root.join("data").join("logs");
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
    .current_dir(root.join("backend"))
    .stdin(Stdio::null())
    .stdout(stdout_cfg)
    .stderr(stderr_cfg);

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
      if let Some(child) = spawn_backend_if_needed() {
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
