// Fixed Text-to-Layout Yosys probe design (#062): 4-bit adder.
module adder4(input [3:0] a, input [3:0] b, output [4:0] s);
  assign s = a + b;
endmodule
