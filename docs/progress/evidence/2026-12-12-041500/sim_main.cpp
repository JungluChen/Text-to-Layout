// Fixed C++ harness: reset edge, then 17 increment edges (18 total).
#include "Vcounter.h"
#include "verilated.h"
#include <cstdio>
int main(int argc, char** argv) {
  Verilated::commandArgs(argc, argv);
  Vcounter* top = new Vcounter;
  top->rst = 1; top->clk = 0; top->eval();
  top->clk = 1; top->eval();
  std::printf("COUNT %d\n", top->count);
  top->rst = 0;
  for (int i = 0; i < 17; i++) {
    top->clk = 0; top->eval();
    top->clk = 1; top->eval();
    std::printf("COUNT %d\n", top->count);
  }
  delete top;
  return 0;
}
