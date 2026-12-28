use std::error::Error;
use std::fs;
use std::io::{self, BufRead, Write};
use std::path::Path;
use std::process::ExitCode;

use cangen::check::{check, unusable, Severity};
use cangen::dbc::{parse, Database};
use cangen::diff::{diff, Impact};
use cangen::{cgen, codec, verify};

const USAGE: &str = "\
cangen - check CAN interface definitions and generate embedded C

  cangen check  FILE.dbc...                      report mistakes; exit 1 on errors
  cangen gen    FILE.dbc [-o OUT.h] [--prefix P] [--skip-invalid]
                                                 generate a C99 header
  cangen diff   OLD.dbc NEW.dbc                  list changes; exit 1 if any break the bus
  cangen verify FILE.dbc... [--frames N] [--seed N] [--cc CC]
                                                 compile the generated C and compare it
                                                 with a separate decoder on random frames
  cangen decode FILE.dbc                         read 'ID#HEXBYTES' lines, print signals
";

type Result<T> = std::result::Result<T, Box<dyn Error>>;

/// Positional arguments and `--name value` options, in one pass.
struct Args {
    files: Vec<String>,
    options: Vec<(String, String)>,
    skip_invalid: bool,
}

impl Args {
    fn parse(args: impl Iterator<Item = String>, allowed: &[&str]) -> Result<Self> {
        let mut out = Self {
            files: Vec::new(),
            options: Vec::new(),
            skip_invalid: false,
        };
        let mut args = args;
        while let Some(arg) = args.next() {
            if !allowed.contains(&arg.as_str()) {
                if arg.starts_with('-') {
                    return Err(format!("unknown option {arg}\n\n{USAGE}").into());
                }
                out.files.push(arg);
            } else if arg == "--skip-invalid" {
                out.skip_invalid = true;
            } else {
                let value = args.next().ok_or(format!("{arg} needs a value"))?;
                out.options.push((arg, value));
            }
        }
        Ok(out)
    }

    fn option(&self, name: &str) -> Option<&str> {
        let found = self.options.iter().rev().find(|(n, _)| n == name);
        found.map(|(_, value)| value.as_str())
    }

    fn files<const N: usize>(&self) -> Result<[&String; N]> {
        let files: Vec<&String> = self.files.iter().collect();
        files
            .try_into()
            .map_err(|_| format!("expected {N} file(s)\n\n{USAGE}").into())
    }
}

fn load(path: &str) -> Result<Database> {
    let bytes = fs::read(path).map_err(|e| format!("{path}: {e}"))?;
    // DBC files are often Latin-1; only names and units can be affected.
    Ok(parse(&String::from_utf8_lossy(&bytes)))
}

fn run() -> Result<bool> {
    let mut args = std::env::args().skip(1);
    let command = args.next().unwrap_or_default();
    match command.as_str() {
        "check" => run_check(&Args::parse(args, &[])?),
        "gen" => run_gen(&Args::parse(args, &["-o", "--prefix", "--skip-invalid"])?),
        "diff" => run_diff(&Args::parse(args, &[])?),
        "verify" => run_verify(&Args::parse(args, &["--frames", "--seed", "--cc"])?),
        "decode" => run_decode(&Args::parse(args, &[])?),
        _ => Err(USAGE.into()),
    }
}

fn run_check(args: &Args) -> Result<bool> {
    let mut errors = 0;
    let mut warnings = 0;
    for path in &args.files {
        for finding in check(&load(path)?) {
            println!("{path}:{finding}");
            match finding.severity {
                Severity::Error => errors += 1,
                Severity::Warning => warnings += 1,
            }
        }
    }
    println!(
        "{} file(s): {errors} error(s), {warnings} warning(s)",
        args.files.len()
    );
    Ok(errors == 0)
}

fn run_gen(args: &Args) -> Result<bool> {
    let [path] = args.files()?;
    let db = load(path)?;
    let findings = check(&db);
    let mut errors = findings.iter().filter(|f| f.severity == Severity::Error);
    if !args.skip_invalid && errors.next().is_some() {
        for finding in findings.iter().filter(|f| f.severity == Severity::Error) {
            eprintln!("{path}:{finding}");
        }
        eprintln!("nothing generated; fix the errors or pass --skip-invalid");
        return Ok(false);
    }
    let skip = unusable(&findings);
    for &index in &skip {
        eprintln!("skipped {}", db.messages[index].name);
    }
    let prefix = args.option("--prefix").unwrap_or("can");
    let is_name = |c: char| c.is_ascii_alphanumeric() || c == '_';
    if !prefix.starts_with(|c: char| c.is_ascii_alphabetic()) || !prefix.chars().all(is_name) {
        return Err(format!("'{prefix}' cannot start a C name").into());
    }
    let source = Path::new(path).file_name().unwrap_or_default();
    let header = cgen::generate(&db, prefix, &source.to_string_lossy(), &skip);
    match args.option("-o") {
        Some(out) => fs::write(out, header).map_err(|e| format!("{out}: {e}"))?,
        None => io::stdout().write_all(header.as_bytes())?,
    }
    Ok(true)
}

fn run_diff(args: &Args) -> Result<bool> {
    let [old, new] = args.files()?;
    let changes = diff(&load(old)?, &load(new)?);
    for change in &changes {
        println!("{change}");
    }
    let breaking = changes.iter().filter(|c| c.impact == Impact::Wire).count();
    println!("{} change(s), {breaking} breaking", changes.len());
    Ok(breaking == 0)
}

fn run_verify(args: &Args) -> Result<bool> {
    let frames = args.option("--frames").unwrap_or("1000").parse()?;
    let seed = args.option("--seed").unwrap_or("1").parse()?;
    let cc = args.option("--cc").unwrap_or("cc");
    let dir = std::env::temp_dir().join(format!("cangen-{}", std::process::id()));
    let mut total = verify::Report::default();
    let mut skipped = 0;
    for path in &args.files {
        let db = load(path)?;
        let skip = unusable(&check(&db));
        let report = verify::verify(&db, &skip, frames, seed, cc, &dir)
            .map_err(|e| format!("{path}: {e}"))?;
        for mismatch in report.mismatches.iter().take(5) {
            println!("{path}: {mismatch}");
        }
        skipped += skip.len();
        total.messages += report.messages;
        total.signals += report.signals;
        total.frames += report.frames;
        total.values += report.values;
        total.mismatches.extend(report.mismatches);
    }
    let _ = fs::remove_dir_all(&dir);
    println!(
        "{} file(s): {} messages, {} signals, {} frames, {} values compared, {} mismatch(es); \
         {skipped} invalid message(s) skipped",
        args.files.len(),
        total.messages,
        total.signals,
        total.frames,
        total.values,
        total.mismatches.len()
    );
    Ok(total.mismatches.is_empty())
}

fn run_decode(args: &Args) -> Result<bool> {
    let [path] = args.files()?;
    let db = load(path)?;
    let skip = unusable(&check(&db));
    let mut out = io::BufWriter::new(io::stdout().lock());
    for line in io::stdin().lock().lines() {
        let line = line?;
        if line.trim().is_empty() {
            continue;
        }
        let (id, hex) = line.trim().split_once('#').ok_or("expected ID#HEXBYTES")?;
        // As in candump, a 29-bit identifier is written with 8 digits.
        let extended = id.len() == 8;
        let id = u32::from_str_radix(id, 16)?;
        let data = (0..hex.len() / 2)
            .map(|i| u8::from_str_radix(hex.get(i * 2..i * 2 + 2).unwrap_or("?"), 16))
            .collect::<std::result::Result<Vec<u8>, _>>()?;
        let found = db
            .messages
            .iter()
            .enumerate()
            .find(|(i, m)| !skip.contains(i) && m.id == id && m.extended == extended);
        let Some((_, message)) = found else {
            writeln!(out, "{line} unknown")?;
            continue;
        };
        if data.len() != usize::from(message.len) {
            writeln!(out, "{line} {} wrong length", message.name)?;
            continue;
        }
        write!(out, "{line} {}", message.name)?;
        for (signal, raw) in message.signals.iter().zip(codec::decode(message, &data)) {
            if let Some(raw) = raw {
                write!(out, " {}={}", signal.name, codec::to_physical(signal, raw))?;
            }
        }
        writeln!(out)?;
    }
    Ok(true)
}

fn main() -> ExitCode {
    match run() {
        Ok(true) => ExitCode::SUCCESS,
        Ok(false) => ExitCode::from(1),
        Err(error) => {
            eprintln!("{error}");
            ExitCode::from(2)
        }
    }
}
