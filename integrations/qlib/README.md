# Qlib v0.9.7 conversion fixture

`dump_bin.py` is the unmodified MIT-licensed upstream file from [microsoft/qlib v0.9.7](https://raw.githubusercontent.com/microsoft/qlib/v0.9.7/scripts/dump_bin.py). The upstream Git blob is `cb8ed72dabbbd990edb7c5ec14d34356124b7580`. See [LICENSE](LICENSE).

SHA-256 `b8f34c57ce1ef4b1772f3909735e66058f21b25bd7ab8a5f16318822401fe53f`

From the repository root, convert the verified frozen snapshot with:

```sh
.venv/bin/python integrations/qlib/convert_snapshot.py
```

The conversion preserves the snapshot's split-adjusted prices and recorded cash dividends, uses NYSE session date labels, and creates Qlib's local daily binary files with the isolated `.venv-qlib` interpreter. The companion Parquet preserves source precision for labels and the simulation.
