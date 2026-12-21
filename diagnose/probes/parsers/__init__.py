"""Pure functions that turn command output into structured data.

Rules every parser follows:
  * no I/O: input is text (or already-read file contents), output is data. That makes each one testable
    against recorded fixtures in tests/fixtures/<os>/;
  * prefer language-independent signals (JSON, numeric columns, fixed tokens such as "TTL=") over
    translated labels, because Windows output is localised;
  * never raise on odd input: return None / empty results, and let the probe report `inconclusive`.
"""
