#!/usr/bin/env cwl-runner
# Stand-in for the eo: default probes (rd:defaultProbe) in the tests, without Docker or the network: the size of
# the file in bytes.
cwlVersion: v1.2
class: CommandLineTool
baseCommand: [sh, -c, 'echo "{\"value\": $(wc -c < "$0")}" > cwl.output.json']
inputs:
  file:
    type: File
    inputBinding: {position: 1}
outputs:
  value: long
