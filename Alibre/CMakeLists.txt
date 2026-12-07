cmake_minimum_required(VERSION 3.20)
project(AlibreBridgeProject)

set(CMAKE_CXX_STANDARD 17)
set(CMAKE_CXX_STANDARD_REQUIRED ON)

set(ALIBRE_DIR "C:/Program Files/Alibre Design 29.1.1.29133/Program" CACHE PATH "Alibre install dir")

# Apply NOMINMAX globally so Windows.h never collides with std::min / std::max
add_compile_definitions(NOMINMAX)

# 1. Interactive Watcher Executable Target (AlibreWatcher.exe) with TEST defined
add_executable(AlibreWatcher Alibre.cpp)
target_compile_definitions(AlibreWatcher PRIVATE TEST)
target_link_libraries(AlibreWatcher PRIVATE ole32 oleaut32)

# 2. Standalone CLI Executable Target (AlibreCLI.exe)
add_executable(AlibreCLI Alibre.cpp)
target_link_libraries(AlibreCLI PRIVATE ole32 oleaut32)

# 3. Shared Library DLL Target (AlibreBridge.dll)
add_library(AlibreBridge SHARED Alibre.cpp)
target_compile_definitions(AlibreBridge PRIVATE BUILD_AS_DLL)
target_link_libraries(AlibreBridge PRIVATE ole32 oleaut32)

# Remove the "lib" prefix if using MinGW so the output filename is AlibreBridge.dll
set_target_properties(AlibreBridge PROPERTIES PREFIX "")