mod print;
mod studio;
mod animate;
use std::env;
use std::fs;
use std::process;

fn print_usage() {
    println!(
        "gsl-cli (Rust native core v{})\n\
         Usage:\n\
           gsl-cli lex <file.gsl>              Tokenize GSL source\n\
           gsl-cli gir <file.gsl> [--variant name] [--time seconds]              Compile GSL source to unified GIR v0.2 JSON\n\
           gsl-cli svg <file.gsl|file.gir> [--variant name] [--time seconds] [--page <id|index>]  Render GSL source to standalone SVG natively\n\
           gsl-cli animate <file.gsl> --duration seconds --out file.gif [--fps 12] [--ppi 96] [--variant name] [--page id|index]\n\
           gsl-cli pdf <file.gsl|file.gir> --out file.pdf [--crop-marks] [--no-bleed] [--proof|--convert-cmyk] [--pdfx-validator executable] [--page id|index] [--tagged|--pdf-ua] [--language en] [--title title] [--ua-validator verapdf]\n\
           gsl-cli preflight <file.gsl|file.gir> [--json] [--min-ppi n] [--max-tac n] [--ppi n] [--require-cmyk]\n\
           gsl-cli proof <file.gsl|file.gir> --out proof.png [--page id|index] [--ppi 144] [--gamut-warning] [--json]\n\
           gsl-cli separate <file.gsl|file.gir> --out-dir plates [--page id|index] [--ppi 150] [--tac-limit 300] [--no-overprint] [--json]\n\
           gsl-cli batch <template.gsl> --data records.csv|records.json (--out batch.pdf | --chunk-size n --out-dir new_directory [--jobs n]) [--start 1] [--limit n] [--json]\n\
           gsl-cli impose <file.gsl|file.gir> --out sheets.pdf [--data records.csv|records.json --order sequential|cut-and-stack --start 1 --limit n] [--mode step-and-repeat|saddle-stitch] [--sheet SRA3|auto|WxH] [--optimize] [--copies n] [--margin mm] [--gutter mm] [--duplex] [--flip long-edge|short-edge] [--back-offset-x mm] [--back-offset-y mm] [--creep mm] [--no-crop-marks] [--json]\n\
           Print commands accept --variant name and --time seconds for source files.\n\
           gsl-cli studio [file.gsl] [--port 8765]      Run the local Rust editor\n\
           gsl-cli geom <w_mm> <h_mm> <ppi>            Compute exact pixel dimensions\n\
           gsl-cli --help                              Show this help message", env!("CARGO_PKG_VERSION")
    );
}

fn main() {
    let args: Vec<String> = env::args().collect();
    if args.len() < 2 {
        print_usage();
        process::exit(2);
    }
    let mut page_sel = None;
    let mut variant = None;
    let mut seconds = 0.;
    if matches!(args[1].as_str(), "gir" | "svg") && args.len() > 3 {
        for pair in args[3..].chunks(2) {
            match pair {
                [flag, value] if flag == "--page" && args[1] == "svg" => page_sel = Some(value.as_str()),
                [flag, value] if flag == "--variant" && !args[2].ends_with(".gir") => variant = Some(value.as_str()),
                [flag, value] if flag == "--time" && !args[2].ends_with(".gir") => seconds = value.parse().unwrap_or(f64::NAN),
                _ => { eprintln!("Invalid option {}", pair[0]); process::exit(2); }
            }
        }
    }
    match args[1].as_str() {
        "--help" | "-h" | "help" => {
            print_usage();
        }
        "pdf" | "preflight" | "proof" | "separate" | "impose" | "batch" if args.len() >= 3 => {
            match print::run(&args[1..]) {
                Ok(true) => (),
                Ok(false) => process::exit(4),
                Err(error) => {
                    eprintln!("Print error: {error}");
                    process::exit(2);
                }
            }
        }
        "studio" => {
            if let Err(error) = studio::run(&args[2..]) {
                eprintln!("Studio error: {error}");
                process::exit(2);
            }
        }
        "animate" if args.len() >= 3 => {
            if let Err(error) = animate::run(&args[2..]) {
                eprintln!("Animation error: {error}");
                process::exit(2);
            }
        }
        "lex" if args.len() >= 3 => {
            let src = fs::read_to_string(&args[2]).unwrap_or_else(|e| {
                eprintln!("I/O error: {}", e);
                process::exit(3);
            });
            match gsl_syntax::tokenize(&src) {
                Ok(toks) => println!("Tokenized {} tokens cleanly.", toks.len()),
                Err(e) => {
                    eprintln!("Lex error: {}", e);
                    process::exit(2);
                }
            }
        }
        "gir" if args.len() >= 3 => {
            let src = fs::read_to_string(&args[2]).unwrap_or_else(|e| {
                eprintln!("I/O error: {}", e);
                process::exit(3);
            });
            let path = std::path::Path::new(&args[2]).canonicalize().unwrap_or_else(|_| args[2].clone().into());
            let base = path.parent().and_then(|p| p.to_str()).unwrap_or(".");
            match gsl_gir::compile_with_options(&src, base, variant, seconds) {
                Ok(json) => println!("{}", json),
                Err(e) => {
                    eprintln!("Compile error: {}", e);
                    process::exit(2);
                }
            }
        }
        "svg" if args.len() >= 3 => {
            let src = fs::read_to_string(&args[2]).unwrap_or_else(|e| {
                eprintln!("I/O error: {}", e);
                process::exit(3);
            });
            let base = std::path::Path::new(&args[2]).parent().filter(|p| !p.as_os_str().is_empty()).unwrap_or(std::path::Path::new("."));
            let render = if args[2].ends_with(".gir") {
                gsl_gir::gir_to_svg_at(&src, page_sel, Some(base))
            } else {
                gsl_syntax::parse_document_with_options(&src, variant, seconds).and_then(|doc|gsl_gir::document_to_svg_at(&doc,page_sel,Some(base)))
            };
            match render {
                Ok(svg) => print!("{}", svg),
                Err(e) => {
                    eprintln!("SVG render error: {}", e);
                    process::exit(2);
                }
            }
        }
        "geom" if args.len() >= 5 => {
            let w: i128 = args[2].parse().unwrap_or(210);
            let h: i128 = args[3].parse().unwrap_or(297);
            let ppi: i128 = args[4].parse().unwrap_or(300);
            println!(
                "{}x{}mm @ {}ppi = {}x{} px",
                w,
                h,
                ppi,
                gsl_units::Length::from_mm(w).to_pixels(ppi),
                gsl_units::Length::from_mm(h).to_pixels(ppi)
            );
        }
        other => {
            eprintln!("Unknown subcommand '{}'. Run 'gsl-cli --help' for usage.", other);
            process::exit(4);
        }
    }
}
