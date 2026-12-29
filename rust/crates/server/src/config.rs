use std::env;
use std::path::PathBuf;

#[derive(Debug, Clone)]
pub struct Config {
    pub host: String,
    pub port: u16,
    pub database_url: String,
    pub db_max_connections: u32,
    pub static_dir: PathBuf,
    pub home_template_path: PathBuf,
    pub maptiler_api_key: Option<String>,
    pub log_format: String,
}

impl Config {
    pub fn from_env() -> Self {
        let _ = dotenvy::dotenv();

        let host = env::var("HOST").unwrap_or_else(|_| "0.0.0.0".to_string());
        let port = env::var("PORT")
            .ok()
            .and_then(|v| v.parse::<u16>().ok())
            .unwrap_or(8081);

        let database_url = resolve_database_url();

        let db_max_connections = env::var("DB_MAX_CONNECTIONS")
            .ok()
            .and_then(|v| v.parse::<u32>().ok())
            .unwrap_or(20);

        let static_dir = resolve_existing_path(
            env::var("STATIC_ROOT").ok().or_else(|| env::var("STATIC_DIR").ok()),
            &[
                "frontend",
                "../frontend",
                "../../frontend",
                "../../../frontend",
                "/opt/app/frontend",
            ],
        );

        let home_template_path = resolve_existing_path(
            env::var("HOME_TEMPLATE_PATH").ok(),
            &[
                "frontend/index.html",
                "../frontend/index.html",
                "../../frontend/index.html",
                "../../../frontend/index.html",
                "/opt/app/frontend/index.html",
            ],
        );

        let maptiler_api_key = env::var("MAPTILER_API_KEY")
            .ok()
            .map(|v| v.trim().to_string())
            .filter(|v| !v.is_empty());

        let log_format = env::var("LOG_FORMAT").unwrap_or_else(|_| "json".to_string());

        Self {
            host,
            port,
            database_url,
            db_max_connections,
            static_dir,
            home_template_path,
            maptiler_api_key,
            log_format,
        }
    }
}

pub fn normalize_database_url(raw: &str) -> String {
    if let Some(rest) = raw.strip_prefix("postgis://") {
        format!("postgres://{rest}")
    } else {
        raw.to_string()
    }
}

fn resolve_database_url() -> String {
    if let Ok(raw) = env::var("DATABASE_URL") {
        if !raw.trim().is_empty() {
            return normalize_database_url(raw.trim());
        }
    }
    let user = env::var("POSTGRES_USER").unwrap_or_else(|_| "water_monitor".to_string());
    let pass = env::var("POSTGRES_PASSWORD").unwrap_or_else(|_| "water_monitor".to_string());
    let host = env::var("POSTGRES_HOST").unwrap_or_else(|_| "db".to_string());
    let port = env::var("POSTGRES_PORT").unwrap_or_else(|_| "5432".to_string());
    let db = env::var("POSTGRES_DB").unwrap_or_else(|_| "water_monitor".to_string());
    format!("postgres://{user}:{pass}@{host}:{port}/{db}")
}

fn resolve_existing_path(preferred: Option<String>, candidates: &[&str]) -> PathBuf {
    if let Some(p) = preferred {
        let pb = PathBuf::from(&p);
        if pb.exists() {
            return pb;
        }
    }
    for c in candidates {
        let pb = PathBuf::from(c);
        if pb.exists() {
            return pb;
        }
    }
    PathBuf::from(candidates[0])
}
