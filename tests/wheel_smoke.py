"""Run from outside the checkout using a non-editable wheel installation."""
from pathlib import Path
from gsl import __file__ as installed
from gsl.sdk import GSLProject
from gsl.studio_server import STUDIO_HTML

assert not Path(installed).resolve().is_relative_to(Path(__file__).resolve().parents[1])
assert STUDIO_HTML.is_file()
job = GSLProject('document sample {size: 10mm 10mm; page front { rect box {size: 5mm 5mm;} } }')
assert job.gir.id == "sample"
assert job.gir.from_json(job.gir.to_json()).id == "sample"
assert job.preflight().passed
