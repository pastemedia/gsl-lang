//! C99 ABI exports matching sdk/include/gsl.h for BLOOD & Omega Graphics SDK bindings.

use std::ffi::{CStr, CString};
use std::os::raw::c_char;

static VERSION_CSTR: &[u8] = concat!(env!("CARGO_PKG_VERSION"), "\0").as_bytes();

#[no_mangle]
pub extern "C" fn gsl_version() -> *const c_char {
    VERSION_CSTR.as_ptr() as *const c_char
}

#[no_mangle]
pub extern "C" fn gsl_mm_to_pixels(mm: i64, ppi: i64) -> i64 {
    gsl_units::Length::from_mm(mm as i128).to_pixels(ppi as i128)
}

/// # Safety
/// The input must be null or a readable NUL-terminated string valid for the duration of the call.
#[no_mangle]
pub unsafe extern "C" fn gsl_count_tokens(utf8_source: *const c_char) -> i64 {
    if utf8_source.is_null() {
        return -2;
    }
    let Ok(s) = CStr::from_ptr(utf8_source).to_str() else {
        return -2;
    };
    match gsl_syntax::tokenize(s) {
        Ok(toks) => toks.len() as i64,
        Err(_) => -2,
    }
}

/// # Safety
/// The input must be null or a readable NUL-terminated string valid for the duration of the call.
#[no_mangle]
pub unsafe extern "C" fn gsl_compile_to_gir_json(utf8_source: *const c_char) -> *mut c_char {
    if utf8_source.is_null() {
        return std::ptr::null_mut();
    }
    let Ok(s) = CStr::from_ptr(utf8_source).to_str() else {
        return std::ptr::null_mut();
    };
    match gsl_gir::compile_to_gir_json(s) {
        Ok(json) => CString::new(json).map(|c| c.into_raw()).unwrap_or(std::ptr::null_mut()),
        Err(_) => std::ptr::null_mut(),
    }
}

/// # Safety
/// The input must be null or a readable NUL-terminated string valid for the duration of the call.
#[no_mangle]
pub unsafe extern "C" fn gsl_compile_to_svg(utf8_source: *const c_char) -> *mut c_char {
    if utf8_source.is_null() {
        return std::ptr::null_mut();
    }
    let Ok(s) = CStr::from_ptr(utf8_source).to_str() else {
        return std::ptr::null_mut();
    };
    match gsl_gir::compile_to_svg(s) {
        Ok(svg) => CString::new(svg).map(|c| c.into_raw()).unwrap_or(std::ptr::null_mut()),
        Err(_) => std::ptr::null_mut(),
    }
}

/// # Safety
/// Pass null or an uncopied, unmodified pointer returned by a GSL compile function, exactly once.
#[no_mangle]
pub unsafe extern "C" fn gsl_free_string(ptr: *mut c_char) {
    if !ptr.is_null() {
        let _ = CString::from_raw(ptr);
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::ffi::CString;

    #[test]
    fn ffi_compiles_svg_and_frees_cleanly() {
        let src = CString::new(
            r#"document c { size: 90mm 55mm; page p { layer l { rect r { at: 0mm 0mm; size: 90mm 55mm; fill: #0ea5e9; } } } }"#,
        )
        .unwrap();
        unsafe {
            let ptr = gsl_compile_to_svg(src.as_ptr());
            assert!(!ptr.is_null());
            let svg = CStr::from_ptr(ptr).to_str().unwrap();
            assert!(svg.contains("<svg "));
            assert!(svg.contains("id=\"r\""));
            gsl_free_string(ptr);
        }
    }
}

#[cfg(target_arch = "wasm32")]
#[wasm_bindgen::prelude::wasm_bindgen(js_name = renderGir)]
pub fn render_gir(json: &str, page: Option<String>) -> Result<String, String> {
    gsl_gir::gir_to_svg_page(json, page.as_deref())
}

#[cfg(target_arch = "wasm32")]
#[wasm_bindgen::prelude::wasm_bindgen(js_name = renderSource)]
pub fn render_source(source: &str, page: Option<String>) -> Result<String, String> {
    gsl_gir::compile_to_svg_page(source, page.as_deref())
}
