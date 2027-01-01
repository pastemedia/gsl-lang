/* GSL (Graphic Styling Language) C99 FFI Header v0.6.0
 * Embeddable C ABI for BLOOD, Omega Graphics SDK, and native desktop/server hosts.
 */
#ifndef GSL_H
#define GSL_H

#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

/* Returns static semantic version string (e.g. "0.6.0"). Do not free. */
const char *gsl_version(void);

/* Exact physical-unit conversion: integer mm at integer ppi -> half-to-even rounded pixels. */
int64_t gsl_mm_to_pixels(int64_t mm, int64_t ppi);

/* Lexes UTF-8 GSL source and returns token count, or -2 on syntax error. */
int64_t gsl_count_tokens(const char *utf8_source);

/* Parses and compiles UTF-8 GSL source to a newly allocated GIR JSON string (free via gsl_free_string), or NULL on error. */
char *gsl_compile_to_gir_json(const char *utf8_source);

/* Parses and renders UTF-8 GSL source to a newly allocated standalone SVG string (free via gsl_free_string), or NULL on error. */
char *gsl_compile_to_svg(const char *utf8_source);

/* Frees strings allocated by gsl-ffi. */
void gsl_free_string(char *ptr);

#ifdef __cplusplus
}
#endif

#endif /* GSL_H */
