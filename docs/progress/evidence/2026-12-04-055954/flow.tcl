puts "MAGIC-PROBE-START"
box 0 0 20 10
paint ndiff
box 8 -5 12 15
paint poly
box 30 0 50 10
paint metal1
save magicprobe
puts "MAGIC-PROBE-SAVED"
drc check
drc catchup
drc count total
puts "MAGIC-PROBE-DRC-DONE"
extract
puts "MAGIC-PROBE-EXTRACT-DONE"
gds write magicprobe.gds
puts "MAGIC-PROBE-GDS-DONE"
quit -noprompt
