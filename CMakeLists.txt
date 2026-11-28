cmake_minimum_required(VERSION 3.20)
file(READ "${CMAKE_CURRENT_SOURCE_DIR}/releases/release.json" release_json)
string(JSON release_version GET "${release_json}" version)
project(YoungLionExample VERSION "${release_version}" LANGUAGES CXX)

add_executable(younglion-example src/main.cpp)
target_compile_features(younglion-example PRIVATE cxx_std_17)
set_property(TARGET younglion-example PROPERTY MSVC_RUNTIME_LIBRARY "MultiThreaded$<$<CONFIG:Debug>:Debug>")
install(TARGETS younglion-example RUNTIME DESTINATION bin)
install(FILES LICENSE DESTINATION .)

include(CTest)
if(BUILD_TESTING)
  add_test(NAME cli-smoke COMMAND younglion-example)
  set_tests_properties(cli-smoke PROPERTIES PASS_REGULAR_EXPRESSION "YoungLion example")
endif()

include(CPack)
