// Fixed Text-to-Layout OpenSTA probe design (#082): two buffers.
module top(input clk, input d, output q);
  wire n1;
  BUF1 u1 (.A(d), .Y(n1));
  BUF1 u2 (.A(n1), .Y(q));
endmodule
