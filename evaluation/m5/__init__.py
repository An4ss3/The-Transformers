"""M5 evaluation (offline; never creates a live provider).

Two complementary suites on fixed synthetic inputs:

* release gate (``runner``, ``dataset``, ``metrics``, ``validation``; Yahya): 16 frozen
  raw-input boundary cases, official benchmarks, TrustGate mutations and latency, written
  by ``scripts/m5_evaluate.py`` to a new ``--out`` file;
* benchmark (``generalization``, ``extraction``, ``experiments``, ``security``,
  ``compliance``, ``live``, ``visual_controls``, ``figures``; Anasse): 44 frozen
  generalization scenarios, acceptance, security matrix, ablations, genuine live baseline
  analysis and figures, written by ``scripts/m5_benchmark.py`` to ``results/m5/``.

Evaluation code only: with the tests, the only place that reads reference labels.
"""
