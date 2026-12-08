#!/usr/bin/env cwl-runner
# Count the features of vector files, one file at a time. Time grows with the features of all files (eo:FeatureCount
# of each file, added up: its default aggregation rd:Sum); memory with those of the largest file (rd:Max).
# Placeholder command.
cwlVersion: v1.2
class: CommandLineTool
$schemas: [../vocabularies/eo-formats.owl]  # domain vocabulary: formats, eo: measures
$namespaces:
  eo: "https://dfg-sos.github.io/ontologies/eo-formats#"
  rd: "https://dfg-sos.github.io/ontologies/resource-demand#"
baseCommand: [wc, -c]
stdout: count.txt
hints:
  ResourceRequirement:
    rd:ramDemand:                          # O(l)
      - {l: rd:Linear}
    rd:timeDemand:                         # O(f)
      - {f: rd:Linear}
inputs:
  layers:
    type: File[]
    format: eo:Vector
    inputBinding: {position: 1}
    rd:complexityVariables:
      - {symbol: f, measure: eo:FeatureCount}
      - {symbol: l, measure: eo:FeatureCount, aggregation: rd:Max}
outputs:
  count: {type: stdout}
