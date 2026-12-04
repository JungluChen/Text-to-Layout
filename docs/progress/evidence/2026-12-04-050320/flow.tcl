read_lef tech.lef
read_lef cells.lef
read_verilog top.v
link_design top
initialize_floorplan -die_area "0 0 200 200" -core_area "10 10 190 190" -site core
make_tracks
place_pins -hor_layers metal1 -ver_layers metal2
global_placement -density 0.5
detailed_placement
check_placement -verbose
write_def out.def
