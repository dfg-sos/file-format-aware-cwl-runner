#!/usr/bin/env cwl-runner
# Read a file once, then write 4^depth tiles (as a quadtree split of depth d does). The tile count grows with
# base 4, not the default 2 of rd:Exponential: a factor gives its base as {complexity: rd:Exponential, base: 4}.
cwlVersion: v1.2
class: CommandLineTool
$namespaces:
  rd: "https://dfg-sos.github.io/ontologies/resource-demand#"
baseCommand: [sh, -c, 'wc -c < "$1" > size.txt; i=0; while [ $i -lt $((1 << (2 * $0))) ]; do : > tile_$i.txt; i=$((i + 1)); done']
hints:
  ResourceRequirement:
    rd:ramDemand:                          # O(1)
      - {}
    rd:timeDemand:                         # O(b + 4^d)
      - {b: rd:Linear}
      - {d: {complexity: rd:Exponential, base: 4}}
inputs:
  depth:
    type: int
    inputBinding: {position: 1}
    rd:complexityVariables:
      - {symbol: d, measure: rd:Value}
  file:
    type: File
    inputBinding: {position: 2}
    rd:complexityVariables:
      - {symbol: b, measure: rd:FileSize}
outputs:
  tiles: {type: 'File[]', outputBinding: {glob: 'tile_*.txt'}}
