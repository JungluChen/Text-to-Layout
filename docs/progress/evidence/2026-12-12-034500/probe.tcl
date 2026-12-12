read_liberty probe.lib
read_verilog probe.v
link_design top
create_clock -name clk -period 1.0 [get_ports clk]
set_input_delay -clock clk 0.0 [get_ports d]
set_output_delay -clock clk 0.0 [get_ports q]
set_input_transition 0.01 [get_ports d]
set_max_delay 1.0 -from [get_ports d] -to [get_ports q]
report_checks -path_delay max -digits 4 > timing_report.txt
puts "WORST_SLACK_NS [sta::worst_slack -max]"
exit
