// Fixed Text-to-Layout UHDM probe (#085): construct/save/restore.
// Design work@top: top module with leaf children u_add1/u_add2,
// each with ports a/b (input, dir=1) and y (output, dir=2).
#include <iostream>
#include <string>
#include <utility>
#include <vector>
#include "uhdm/uhdm.h"
using namespace UHDM;
static void print_designs(const std::vector<vpiHandle>& designs) {
  for (vpiHandle dh : designs) {
    std::cout << "DESIGN " << vpi_get_str(vpiName, dh) << "\n";
    vpiHandle itr = vpi_iterate(uhdmallModules, dh);
    if (itr) {
      while (vpiHandle top = vpi_scan(itr)) {
        std::cout << "TOP " << vpi_get_str(vpiDefName, top) << " "
                  << vpi_get_str(vpiFullName, top) << "\n";
        vpiHandle mitr = vpi_iterate(vpiModule, top);
        if (mitr) {
          while (vpiHandle child = vpi_scan(mitr)) {
            std::cout << "CHILD " << vpi_get_str(vpiName, child) << " "
                      << vpi_get_str(vpiDefName, child) << "\n";
            vpiHandle pitr = vpi_iterate(vpiPort, child);
            if (pitr) {
              while (vpiHandle port = vpi_scan(pitr)) {
                std::cout << "PORT " << vpi_get_str(vpiName, child) << "."
                          << vpi_get_str(vpiName, port)
                          << " dir=" << vpi_get(vpiDirection, port) << "\n";
              }
            }
          }
        }
      }
    }
  }
}
int main(int argc, char** argv) {
  if (argc != 3) {
    std::cerr << "usage: uhdm_probe build|read file.uhdm\n";
    return 2;
  }
  std::string mode = argv[1];
  std::string file = argv[2];
  Serializer serializer;
  if (mode == "build") {
    design* d = serializer.MakeDesign();
    d->VpiName("work@top");
    module_inst* top = serializer.MakeModule_inst();
    top->VpiTopModule(true);
    top->VpiDefName("top");
    top->VpiName("top");
    top->VpiFullName("work@top");
    top->VpiParent(d);
    auto* children = serializer.MakeModule_instVec();
    for (const char* name : {"u_add1", "u_add2"}) {
      module_inst* leaf = serializer.MakeModule_inst();
      leaf->VpiDefName("leaf");
      leaf->VpiName(name);
      leaf->VpiParent(top);
      leaf->VpiFullName(std::string("work@top.") + name);
      auto* ports = serializer.MakePortVec();
      for (auto [pname, dir] :
           {std::pair{"a", vpiInput}, {"b", vpiInput}, {"y", vpiOutput}}) {
        port* p = serializer.MakePort();
        p->VpiName(pname);
        p->VpiDirection(dir);
        p->VpiParent(leaf);
        ports->push_back(p);
      }
      leaf->Ports(ports);
      children->push_back(leaf);
    }
    top->Modules(children);
    auto* all = serializer.MakeModule_instVec();
    all->push_back(top);
    d->AllModules(all);
    auto* tops = serializer.MakeModule_instVec();
    tops->push_back(top);
    d->TopModules(tops);
    std::vector<vpiHandle> designs{serializer.MakeUhdmHandle(uhdmdesign, d)};
    print_designs(designs);
    serializer.Save(file);
    std::cout << "SAVED " << file << "\n";
    return 0;
  }
  if (mode == "read") {
    std::vector<vpiHandle> designs;
    try {
      designs = serializer.Restore(file);
    } catch (const std::exception& e) {
      std::cout << "RESTORE_FAILED " << e.what() << "\n";
      return 3;
    }
    print_designs(designs);
    std::cout << "RESTORED " << designs.size() << "\n";
    return designs.empty() ? 1 : 0;
  }
  return 2;
}
