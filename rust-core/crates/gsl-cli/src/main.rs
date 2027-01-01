use std::env;
use std::fs;
use std::process;

fn print_usage() {
    println!(
        "gsl-cli (Rust native core v0.6.0)\n\
         Usage:\n\
           gsl-cli lex <file.gsl>              Tokenize GSL source\n\
           gsl-cli gir <file.gsl>              Compile GSL source to unified GIR v0.2 JSON\n\
           gsl-cli svg <file.gsl> [--page <id|index>]  Render GSL source to standalone SVG natively\n\
           gsl-cli geom <w_mm> <h_mm> <ppi>            Compute exact pixel dimensions\n\
           gsl-cli --help                              Show this help message"
    );
}

fn main() {
    let args: Vec<String> = env::args().collect();
    if args.len() < 2 {
        print_usage();
        process::exit(2);
    }
    match args[1].as_str() {
        "--help" | "-h" | "help" => {
            print_usage();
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
            match gsl_gir::compile_to_gir_json(&src) {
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
            let mut page_sel: Option<&str> = None;
            let mut i = 3;
            while i < args.len() {
                if args[i] == "--page" && i + 1 < args.len() {
                    page_sel = Some(args[i + 1].as_str());
                    i += 2;
                } else {
                    i += 1;
                }
            }
            match gsl_gir::compile_to_svg_page(&src, page_sel) {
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
