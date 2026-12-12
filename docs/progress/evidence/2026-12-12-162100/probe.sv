// Fixed Text-to-Layout Surelog probe design (#084): two leaf adders.
module leaf #(parameter int WIDTH = 4) (
  input  logic [WIDTH-1:0] a,
  input  logic [WIDTH-1:0] b,
  output logic [WIDTH-1:0] y
);
  assign y = a + b;
endmodule

module top (
  input  logic [3:0] a,
  input  logic [3:0] b,
  input  logic [3:0] c,
  output logic [3:0] y
);
  logic [3:0] mid;
  leaf #(.WIDTH(4)) u_add1 (.a(a), .b(b), .y(mid));
  leaf #(.WIDTH(4)) u_add2 (.a(mid), .b(c), .y(y));
endmodule
