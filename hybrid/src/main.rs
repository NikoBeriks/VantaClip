//! Ephemeral bounded HLS I/O worker. No database, credentials, project paths or command execution.
use reqwest::{blocking::Client, redirect::Policy, Url};
use serde::Deserialize;
use std::{
    fs::{self, OpenOptions},
    io::{self, BufRead, Read, Write},
    sync::atomic::{AtomicU64, AtomicUsize, Ordering},
    thread,
    time::Duration,
};

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Batch {
    protocol: u32,
    slots: usize,
    budget: u64,
    urls: Vec<String>,
    #[serde(default)]
    names: Vec<String>,
}

fn valid_name(name: &str) -> bool {
    if name.is_empty() || name.len() > 64 { return false; }
    let Some((stem, ext)) = name.rsplit_once('.') else { return false; };
    if !matches!(ext, "ts" | "mp4" | "m4s") { return false; }
    !stem.is_empty() && stem.bytes().all(|b| b.is_ascii_alphanumeric() || b == b'_')
}

fn fetch(client: &Client, url: &str, name: &str, left: &AtomicU64) -> Result<(), &'static str> {
    if !valid_name(name) { return Err("name"); }
    let u = Url::parse(url).map_err(|_| "url")?;
    let domain = u.domain().ok_or("domain")?;
    if u.scheme() != "https" || u.port_or_known_default() != Some(443)
        || !u.username().is_empty() || u.password().is_some()
        || ![".ttvnw.net", ".twitch.tv", ".cloudfront.net", ".twitchcdn.net"]
            .iter().any(|d| domain.ends_with(*d)) {
        return Err("domain");
    }
    let mut res = client.get(u).send().map_err(|_| "network")?;
    if res.status().as_u16() != 200 { return Err("http"); }
    let temp = format!("{name}.part");
    let mut out = OpenOptions::new().write(true).create_new(true).open(&temp).map_err(|_| "file")?;
    let mut buf = [0u8; 65536];
    let mut size = 0u64;
    let expected = res.content_length();
    loop {
        let n = res.read(&mut buf).map_err(|_| "read")?;
        if n == 0 { break; }
        size += n as u64;
        if size > 64 << 20 || left.try_update(Ordering::AcqRel, Ordering::Acquire,
                |v| v.checked_sub(n as u64)).is_err() { return Err("budget"); }
        out.write_all(&buf[..n]).map_err(|_| "write")?;
    }
    if size == 0 || expected.is_some_and(|v| v != size) { return Err("short"); }
    out.sync_all().map_err(|_| "sync")?;
    drop(out);
    fs::rename(temp, name).map_err(|_| "commit")
}

fn run(batch: Batch) -> Result<u64, &'static str> {
    if batch.protocol != 1 || batch.urls.is_empty() || batch.urls.len() > 256
        || !(1..=4).contains(&batch.slots)
        || (!batch.names.is_empty() && batch.names.len() != batch.urls.len()) {
        return Err("protocol");
    }
    let names: Vec<String> = if batch.names.is_empty() {
        (0..batch.urls.len()).map(|i| format!("{i}.ts")).collect()
    } else {
        if !batch.names.iter().all(|n| valid_name(n)) { return Err("name"); }
        batch.names
    };
    let client = Client::builder().https_only(true).redirect(Policy::none())
        .connect_timeout(Duration::from_secs(8)).timeout(Duration::from_secs(35))
        .build().map_err(|_| "client")?;
    let next = AtomicUsize::new(0);
    let left = AtomicU64::new(batch.budget);
    thread::scope(|scope| {
        let mut workers = Vec::new();
        for _ in 0..batch.slots {
            workers.push(scope.spawn(|| -> Result<(), &'static str> {
                loop {
                    let i = next.fetch_add(1, Ordering::Relaxed);
                    let Some(url) = batch.urls.get(i) else { return Ok(()) };
                    if let Err(e) = fetch(&client, url, &names[i], &left) {
                        next.store(batch.urls.len(), Ordering::Release);
                        return Err(e);
                    }
                }
            }));
        }
        for worker in workers { worker.join().map_err(|_| "worker")??; }
        Ok(batch.budget - left.load(Ordering::Acquire))
    })
}

fn main() {
    let mut line = String::new();
    if io::stdin().lock().take(2 << 20).read_line(&mut line).is_err() { std::process::exit(2); }
    // The parent keeps stdin open as a lease. An orphan cannot continue downloading.
    thread::spawn(|| {
        let _ = io::stdin().read(&mut [0u8]);
        std::process::exit(3)
    });
    let result = serde_json::from_str::<Batch>(&line).map_err(|_| "protocol").and_then(run);
    let reply = match result {
        Ok(n) => serde_json::json!({"protocol":1,"bytes":n}),
        Err(e) => serde_json::json!({"protocol":1,"error":e}),
    };
    println!("{}", reply);
}
