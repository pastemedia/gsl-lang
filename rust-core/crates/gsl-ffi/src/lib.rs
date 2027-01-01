//! C99 ABI exports matching sdk/include/gsl.h for BLOOD & Omega Graphics SDK bindings.

use std::ffi::{CStr, CString};
use std::os::raw::c_char;

static VERSION_CSTR: &[u8] = b"0.5.0\0";

#[no_mangle]
pub extern "C" fn gsl_version() -> *const c_char {
    VERSION_CSTR.as_ptr() as *const c_char
}

#[no_mangle]
pub extern "C" fn gsl_mm_to_pixels(mm: i64, ppi: i64) -> i64 {
    gsl_units::Length::from_mm(mm as i128).to_pixels(ppi as i128)
}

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

#[no_mangle]
pub unsafe extern "C" fn gsl_free_string(ptr: *mut c_char) {
    if !ptr.is_null() {
        let _ = CString::from_raw(ptr);
    }
}
