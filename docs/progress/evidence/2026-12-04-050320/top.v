module top(a, y);
  input a;
  output y;
  wire n1;
  BUF_X1 u1 (.A(a), .Y(n1));
  BUF_X1 u2 (.A(n1), .Y(y));
endmodule
