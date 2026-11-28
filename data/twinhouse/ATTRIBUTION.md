# Twin House Experiment IEA EBC Annex 71

Matthias Kersken and Paul Strachan, Fraunhofer IBP / University of Strathclyde (2020), version 2.
[Dataset DOI: 10.24406/fordatis/76.2](https://doi.org/10.24406/fordatis/76.2), [publisher record](https://fordatis.fraunhofer.de/handle/fordatis/161.2).

The published dataset is licensed under [Creative Commons Attribution-ShareAlike 4.0 International](https://creativecommons.org/licenses/by-sa/4.0/). This license also applies to our redistributed transformations of these measurements, data plots, and adapted experiment diagrams. Retain attribution, the license link, and this change notice when distributing adapted data. No endorsement by the original authors is implied. The license of unrelated project code/data is not changed here.

`raw/` contains selected files copied byte-for-byte from the official publication. `raw/provenance.json` records file and archive hashes and official URLs. The publisher describes this as prepared measurement data (`rawdata=false`), not untouched instrument logs.

Changes: selected channels converted from XLSX to numeric arrays; missing `NA`/empty entries retained as NaN; fixed CET timestamps encoded as UTC seconds; duplicate times retained in normalized arrays and excluded from comparison joins. Comparisons use intervals selected by a dosing-off flag and a waiting period as a proxy for source-free CO2 decay; concentration rises in some selected intervals show that this assumption remains unverified. The original observations are not modified. Simulation results, selected periods, and inferred exchange coefficients are our work, not publisher-provided ground truth.

Reproduce normalized arrays: `uv run python -m scripts.prepare_twinhouse_data`.
The two full downloaded archives remain in ignored `.cache/multiroom-research/`; only the selected original files are included here.
