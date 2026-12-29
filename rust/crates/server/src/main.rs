use chrono::Utc;
use serde_json::{json, Map, Value};
use std::net::SocketAddr;
use std::sync::atomic::{AtomicU64, Ordering};
use tokio::net::TcpListener;
use tracing::field::{Field, Visit};
use tracing::span::{Attributes, Id, Record};
use tracing::{Event, Metadata, Subscriber};
use water_monitor_server::build_router;
use water_monitor_server::config::Config;
use water_monitor_server::db::{create_pool, AppState};

struct JsonLogSubscriber {
    next_id: AtomicU64,
    pretty: bool,
}

struct JsonVisitor(Map<String, Value>);

impl Visit for JsonVisitor {
    fn record_debug(&mut self, field: &Field, value: &dyn std::fmt::Debug) {
        self.0
            .insert(field.name().to_string(), json!(format!("{value:?}")));
    }

    fn record_str(&mut self, field: &Field, value: &str) {
        self.0.insert(field.name().to_string(), json!(value));
    }

    fn record_i64(&mut self, field: &Field, value: i64) {
        self.0.insert(field.name().to_string(), json!(value));
    }

    fn record_u64(&mut self, field: &Field, value: u64) {
        self.0.insert(field.name().to_string(), json!(value));
    }

    fn record_bool(&mut self, field: &Field, value: bool) {
        self.0.insert(field.name().to_string(), json!(value));
    }
}

impl Subscriber for JsonLogSubscriber {
    fn enabled(&self, metadata: &Metadata<'_>) -> bool {
        *metadata.level() <= tracing::Level::INFO
    }

    fn new_span(&self, _span: &Attributes<'_>) -> Id {
        Id::from_u64(self.next_id.fetch_add(1, Ordering::Relaxed))
    }

    fn record(&self, _span: &Id, _values: &Record<'_>) {}
    fn record_follows_from(&self, _span: &Id, _follows: &Id) {}

    fn event(&self, event: &Event<'_>) {
        let mut visitor = JsonVisitor(Map::new());
        event.record(&mut visitor);
        let meta = event.metadata();
        if self.pretty {
            println!(
                "[{}] {} {}: {:?}",
                Utc::now().to_rfc3339(),
                meta.level(),
                meta.target(),
                visitor.0
            );
        } else {
            let line = json!({
                "timestamp": Utc::now().to_rfc3339(),
                "level": meta.level().as_str(),
                "target": meta.target(),
                "fields": visitor.0,
            });
            println!("{line}");
        }
    }

    fn enter(&self, _span: &Id) {}
    fn exit(&self, _span: &Id) {}
}

fn init_tracing(log_format: &str) {
    let subscriber = JsonLogSubscriber {
        next_id: AtomicU64::new(1),
        pretty: log_format.eq_ignore_ascii_case("pretty"),
    };
    let _ = tracing::subscriber::set_global_default(subscriber);
}

#[tokio::main]
async fn main() -> Result<(), Box<dyn std::error::Error>> {
    let config = Config::from_env();
    init_tracing(&config.log_format);

    tracing::info!(
        host = %config.host,
        port = config.port,
        static_dir = %config.static_dir.display(),
        home_template = %config.home_template_path.display(),
        "Starting Water Monitor v4 Rust server"
    );

    let pool = create_pool(&config.database_url, config.db_max_connections).await?;
    tokio::spawn(rust_olmoearth::handlers::prewarm_caches(pool.clone()));
    let state = AppState::new(pool, config.clone());
    let app = build_router(state);

    let addr: SocketAddr = format!("{}:{}", config.host, config.port).parse()?;
    let listener = TcpListener::bind(addr).await?;
    tracing::info!(%addr, "Listening");

    axum::serve(listener, app).await?;
    Ok(())
}
