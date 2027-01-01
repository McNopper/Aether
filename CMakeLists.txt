cmake_minimum_required(VERSION 3.28)

project(aether VERSION 1.3.0 LANGUAGES CXX)

list(APPEND CMAKE_MODULE_PATH "${CMAKE_CURRENT_SOURCE_DIR}/cmake")

# Include by absolute path: when Aether is pulled in via FetchContent, a parent
# project may have its own cmake/Platform.cmake earlier on CMAKE_MODULE_PATH,
# which would otherwise shadow this one and leave aether_configure_target undefined.
include("${CMAKE_CURRENT_SOURCE_DIR}/cmake/Platform.cmake")

set(CMAKE_EXPORT_COMPILE_COMMANDS ON)
set(CMAKE_CXX_STANDARD 23)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(CMAKE_CXX_EXTENSIONS OFF)

# ============================================================
# AI-first static analysis (clang-tidy / cppcheck / clang-format)
#
# Canonical setup shared by every repo in the pipeline, ported from the
# Hephaestus cpp/ template. Analysis runs only when the generator emits a
# compile database (Ninja/Makefiles) and the compiler is Clang/GNU-
# compatible; otherwise it is skipped and the project configures/builds
# normally. The analysis *targets* are opt-in; in-build analysis is OFF by
# default so the build is never blocked by findings.
#
# Guarded on PROJECT_IS_TOP_LEVEL so the targets are only defined when this
# project is built standalone: several of these repos are consumed via
# FetchContent by downstream pipeline repos, where redefining the targets
# would clash with the consumer's own.
# ============================================================
if(PROJECT_IS_TOP_LEVEL)
    set(PROJECT_REPORTS_DIR ${CMAKE_BINARY_DIR}/reports)
    file(MAKE_DIRECTORY ${PROJECT_REPORTS_DIR})

    set(PROJECT_ANALYSIS_AVAILABLE FALSE)
    if(CMAKE_EXPORT_COMPILE_COMMANDS
       AND (CMAKE_GENERATOR MATCHES "Ninja" OR CMAKE_GENERATOR MATCHES "Makefiles")
       AND (CMAKE_CXX_COMPILER_ID MATCHES "Clang" OR CMAKE_CXX_COMPILER_ID MATCHES "GNU"))
        set(PROJECT_ANALYSIS_AVAILABLE TRUE)
        message(STATUS "AI-first static analysis enabled (${CMAKE_GENERATOR}, ${CMAKE_CXX_COMPILER_ID})")
    else()
        message(STATUS "AI-first static analysis skipped for this toolchain "
            "(${CMAKE_GENERATOR}, ${CMAKE_CXX_COMPILER_ID}); "
            "use Ninja/Makefiles with a Clang- or GNU-compatible compiler to enable it")
    endif()

    file(GENERATE
        OUTPUT ${PROJECT_REPORTS_DIR}/analysis-status.txt
        CONTENT "analysis=$<BOOL:${PROJECT_ANALYSIS_AVAILABLE}>\ngenerator=${CMAKE_GENERATOR}\ncompiler=${CMAKE_CXX_COMPILER_ID}\n"
    )

    option(ENABLE_CLANG_TIDY "Enable clang-tidy static analysis" ON)
    option(ENABLE_CLANG_TIDY_IN_BUILD "Run clang-tidy during compilation" OFF)
    option(ENABLE_CLANG_FORMAT "Enable clang-format targets" ON)
    option(ENABLE_CPPCHECK "Enable cppcheck static analysis target" ON)
    option(ENABLE_CPPCHECK_IN_BUILD "Run cppcheck alongside the compiler" OFF)

    # Sanitizer lane (Clang/GCC only):
    #   cmake -DAETHER_SANITIZER=address|undefined|thread ...
    set(AETHER_SANITIZER "" CACHE STRING "Sanitizer: address, undefined, or thread (Clang/GCC only)")
    if(AETHER_SANITIZER)
        if(MSVC)
            message(FATAL_ERROR "AETHER_SANITIZER requires Clang/GCC (use a Ninja+clang or WSL configure)")
        endif()
        add_compile_options("-fsanitize=${AETHER_SANITIZER}" -fno-omit-frame-pointer)
        add_link_options("-fsanitize=${AETHER_SANITIZER}")
    endif()
    # Coverage lane (Clang/GCC only):
    #   cmake -DAETHER_COVERAGE=ON -B build/coverage ...   then: python tools/coverage.py
    set(AETHER_COVERAGE OFF CACHE BOOL "Instrument for source coverage (Clang/GCC only)")
    if(AETHER_COVERAGE)
        if(CMAKE_CXX_COMPILER_ID STREQUAL "MSVC")
            message(FATAL_ERROR "AETHER_COVERAGE requires Clang/GCC (use a Ninja+clang or WSL configure)")
        endif()
        if(CMAKE_CXX_COMPILER_ID STREQUAL "Clang")
            add_compile_options(-fprofile-instr-generate -fcoverage-mapping)
            if(CMAKE_CXX_COMPILER_FRONTEND_VARIANT STREQUAL "MSVC")
                # clang-cl + MSVC linker: the profile runtime only links when
                # lld-link drives the link step
                add_link_options(-fprofile-instr-generate -fuse-ld=lld)
            else()
                add_link_options(-fprofile-instr-generate)
            endif()
        else()
            add_compile_options(--coverage)
            add_link_options(--coverage)
        endif()
    endif()


    # All first-party C/C++ sources (clang-format); compiled translation units
    # only (clang-tidy) — headers are analysed transitively via HeaderFilterRegex.
    file(GLOB_RECURSE PROJECT_CXX_SOURCES CONFIGURE_DEPENDS
        "${CMAKE_CURRENT_SOURCE_DIR}/src/*.c"
        "${CMAKE_CURRENT_SOURCE_DIR}/src/*.cc"
        "${CMAKE_CURRENT_SOURCE_DIR}/src/*.cpp"
        "${CMAKE_CURRENT_SOURCE_DIR}/src/*.cxx"
        "${CMAKE_CURRENT_SOURCE_DIR}/src/*.h"
        "${CMAKE_CURRENT_SOURCE_DIR}/src/*.hh"
        "${CMAKE_CURRENT_SOURCE_DIR}/src/*.hpp"
        "${CMAKE_CURRENT_SOURCE_DIR}/src/*.hxx"
        "${CMAKE_CURRENT_SOURCE_DIR}/tests/*.c"
        "${CMAKE_CURRENT_SOURCE_DIR}/tests/*.cc"
        "${CMAKE_CURRENT_SOURCE_DIR}/tests/*.cpp"
        "${CMAKE_CURRENT_SOURCE_DIR}/tests/*.cxx"
        "${CMAKE_CURRENT_SOURCE_DIR}/tests/*.h"
        "${CMAKE_CURRENT_SOURCE_DIR}/tests/*.hh"
        "${CMAKE_CURRENT_SOURCE_DIR}/tests/*.hpp"
        "${CMAKE_CURRENT_SOURCE_DIR}/tests/*.hxx"
    )
    file(GLOB_RECURSE PROJECT_CXX_TUS CONFIGURE_DEPENDS
        "${CMAKE_CURRENT_SOURCE_DIR}/src/*.c"
        "${CMAKE_CURRENT_SOURCE_DIR}/src/*.cc"
        "${CMAKE_CURRENT_SOURCE_DIR}/src/*.cpp"
        "${CMAKE_CURRENT_SOURCE_DIR}/src/*.cxx"
        "${CMAKE_CURRENT_SOURCE_DIR}/tests/*.c"
        "${CMAKE_CURRENT_SOURCE_DIR}/tests/*.cc"
        "${CMAKE_CURRENT_SOURCE_DIR}/tests/*.cpp"
        "${CMAKE_CURRENT_SOURCE_DIR}/tests/*.cxx"
    )

    # ----- clang-tidy -----
    if(ENABLE_CLANG_TIDY AND PROJECT_ANALYSIS_AVAILABLE)
        find_program(CLANG_TIDY_EXE NAMES clang-tidy)
        if(CLANG_TIDY_EXE)
            if(ENABLE_CLANG_TIDY_IN_BUILD)
                set(CMAKE_CXX_CLANG_TIDY "${CLANG_TIDY_EXE}")
                message(STATUS "clang-tidy enabled during build: ${CLANG_TIDY_EXE}")
            else()
                message(STATUS "clang-tidy target enabled: ${CLANG_TIDY_EXE}")
            endif()

            set(CLANG_TIDY_REPORT_DIR ${PROJECT_REPORTS_DIR}/clang-tidy)
            file(MAKE_DIRECTORY ${CLANG_TIDY_REPORT_DIR})

            add_custom_target(tidy
                COMMAND ${CLANG_TIDY_EXE}
                    -p ${CMAKE_BINARY_DIR}
                    --export-fixes=${CLANG_TIDY_REPORT_DIR}/fixes.yaml
                    ${PROJECT_CXX_TUS}
                WORKING_DIRECTORY ${CMAKE_CURRENT_SOURCE_DIR}
                COMMENT "Running clang-tidy; fixes -> ${CLANG_TIDY_REPORT_DIR}/fixes.yaml"
                VERBATIM
            )
        else()
            message(STATUS "clang-tidy not found")
        endif()
    endif()

    # ----- cppcheck -----
    if(ENABLE_CPPCHECK AND PROJECT_ANALYSIS_AVAILABLE)
        list(APPEND CMAKE_MODULE_PATH "${CMAKE_CURRENT_SOURCE_DIR}/cmake")
        include(cppcheck)
    endif()

    # ----- clang-format -----
    if(ENABLE_CLANG_FORMAT)
        find_program(CLANG_FORMAT_EXE NAMES clang-format)
        if(CLANG_FORMAT_EXE)
            add_custom_target(format
                COMMAND ${CLANG_FORMAT_EXE}
                    -i
                    --style=file
                    ${PROJECT_CXX_SOURCES}
                WORKING_DIRECTORY ${CMAKE_CURRENT_SOURCE_DIR}
                COMMENT "Formatting source files with clang-format"
                VERBATIM
            )

            add_custom_target(format-check
                COMMAND ${CLANG_FORMAT_EXE}
                    --dry-run
                    --Werror
                    --style=file
                    ${PROJECT_CXX_SOURCES}
                WORKING_DIRECTORY ${CMAKE_CURRENT_SOURCE_DIR}
                COMMENT "Checking source formatting with clang-format"
                VERBATIM
            )

            message(STATUS "clang-format enabled: ${CLANG_FORMAT_EXE}")
        else()
            message(STATUS "clang-format not found")
        endif()
    endif()

    # ----- Aggregate verification targets -----
    # verify:      build + test (fast default).
    # verify-full: verify + format-check + tidy + cppcheck (opt-in strict).
    add_custom_target(verify
        COMMAND ${CMAKE_COMMAND} --build ${CMAKE_BINARY_DIR} --config $<CONFIG>
        COMMAND ${CMAKE_CTEST_COMMAND} --output-on-failure --build-config $<CONFIG>
        WORKING_DIRECTORY ${CMAKE_BINARY_DIR}
        COMMENT "Fast verification: build + test"
        VERBATIM
    )

    add_custom_target(verify-full
        COMMENT "Full verification: verify + format-check + tidy + cppcheck"
    )
    add_dependencies(verify-full verify)
    if(TARGET format-check)
        add_dependencies(verify-full format-check)
    endif()
    if(TARGET cppcheck)
        add_dependencies(verify-full cppcheck)
    endif()
    if(TARGET tidy)
        add_dependencies(verify-full tidy)
    endif()
endif()

# Use the default dynamic CRT (MD) to match the vcpkg ecosystem and any parent
# project (Harmonia, GoogleTest with shared CRT). Do NOT force MultiThreaded
# (MT/static): it causes RuntimeLibrary mismatches when Aether is linked as a
# FetchContent subproject alongside vcpkg/gtest libraries.

# Dependencies. Aether has no Vulkan / GPU deps.
#   slang-math   — vector / quaternion math
#   tomlplusplus — header-only TOML parser for the .scene.toml / .materials.toml formats
include(FetchContent)
FetchContent_Declare(
    slang_math
    GIT_REPOSITORY https://github.com/McNopper/slang-math.git
    GIT_TAG v1.0.0-pre-alpha
)
FetchContent_MakeAvailable(slang_math)
find_package(tomlplusplus CONFIG REQUIRED)

set(AETHER_SOURCES
    src/aether/format/MaterialLibrary.cpp
    src/aether/format/Morphing.cpp
    src/aether/format/NodeGraph.cpp
    src/aether/format/ObjImporter.cpp
    src/aether/format/OmmImporter.cpp
    src/aether/format/SceneAnimator.cpp
    src/aether/format/SceneParser.cpp
    src/aether/format/SceneSettings.cpp
    src/aether/format/Skinning.cpp
)

add_library(aether_project_options INTERFACE)
aether_configure_target(aether_project_options)

add_library(aether STATIC ${AETHER_SOURCES})
add_library(aether::aether ALIAS aether)

target_include_directories(aether
    PUBLIC "${CMAKE_CURRENT_SOURCE_DIR}/src"
)

target_link_libraries(aether
    # toml++ is a public dependency: the reader layer's public headers (format/SceneParser.hpp,
    # format/SceneAnimator.hpp, format/MaterialKwTables.hpp, format/toml_readers.hpp) include it, and a
    # consumer of that layer must see the same include path. The plain-data layer (types/) does not.
    PUBLIC slang-math::slang-math tomlplusplus::tomlplusplus
    PRIVATE aether_project_options
)

# Path to the canonical asset collection that Aether owns (scene/material
# format files plus the geometry/environment/texture assets they reference).
# Consumers receive this so the renderer can resolve referenced assets.
set(AETHER_ASSETS_DIR "${CMAKE_CURRENT_SOURCE_DIR}/assets" CACHE PATH "Aether canonical assets directory")

# aether-validate — the assembly-gate CLI for .scene.toml (agent-facing thin
# wrapper over the public parser; tools/validate.cpp). Like the tests, only
# built when Aether is the top-level project.
if(PROJECT_IS_TOP_LEVEL)
    add_executable(aether-validate tools/validate.cpp)
    target_link_libraries(aether-validate
        PRIVATE aether::aether aether_project_options
    )
endif()

# Tests only build when Aether is the top-level project.
if(PROJECT_IS_TOP_LEVEL)
    include(CTest)
    if(BUILD_TESTING)
        enable_testing()
        add_subdirectory(tests)
    endif()
endif()

# Static-analysis ctest lane: parallel clang-tidy over
# build/compile_commands.json, classified per the .clang-tidy WarningsAsErrors
# contract. Skips (77) when clang-tidy / Python3 / the database is unavailable.
if(PROJECT_IS_TOP_LEVEL)
    find_package(Python3 COMPONENTS Interpreter QUIET)
    if(Python3_Interpreter_FOUND)
        add_test(NAME test_tidy
                 COMMAND ${Python3_EXECUTABLE} ${CMAKE_SOURCE_DIR}/tools/check_tidy.py)
        set_tests_properties(test_tidy PROPERTIES SKIP_RETURN_CODE 77 LABELS analysis)
        # The architecture gate: the engine (tools/check_arch.py) and the
        # ARCHITECTURE.md contract are vendored in this repository, so the
        # gate needs no per-user install and runs everywhere, CI included.
        add_test(NAME test_arch
                 COMMAND ${Python3_EXECUTABLE} ${CMAKE_SOURCE_DIR}/tools/check_arch.py
                         --repo "${CMAKE_SOURCE_DIR}" --doc "${CMAKE_SOURCE_DIR}/ARCHITECTURE.md")
        set_tests_properties(test_arch PROPERTIES SKIP_RETURN_CODE 77 LABELS analysis RUN_SERIAL TRUE)
        # The documentation gate: tools/check_docs_refs.py is vendored too.
        # A link that resolves to nothing always fails; --strict promotes a
        # dangling backticked path to a finding as well.
        add_test(NAME test_docs_refs
                 COMMAND ${Python3_EXECUTABLE} ${CMAKE_SOURCE_DIR}/tools/check_docs_refs.py
                         "${CMAKE_SOURCE_DIR}" --strict)
        set_tests_properties(test_docs_refs PROPERTIES SKIP_RETURN_CODE 77 LABELS analysis RUN_SERIAL TRUE)
        # The seam gate: tools/check_seams.py and its contract
        # tools/check_seams.toml are vendored too. It turns the include
        # rules of the family's seams (Harmonia PLAN.md, "Architecture
        # seams") into a per-repository check - here, that the plain-data
        # layer (aether/types) includes nothing of the reader layer
        # (aether/format). test_check_seams.py is the gate's self-test on
        # synthetic trees (CPU only, no build).
        add_test(NAME test_seams
                 COMMAND ${Python3_EXECUTABLE} ${CMAKE_SOURCE_DIR}/tools/check_seams.py
                         --repo "${CMAKE_SOURCE_DIR}")
        set_tests_properties(test_seams PROPERTIES SKIP_RETURN_CODE 77 LABELS analysis RUN_SERIAL TRUE)
        add_test(NAME test_check_seams
                 COMMAND ${Python3_EXECUTABLE} ${CMAKE_SOURCE_DIR}/tools/test_check_seams.py)
        set_tests_properties(test_check_seams PROPERTIES LABELS analysis RUN_SERIAL TRUE)
        add_test(NAME test_check_dead
                 COMMAND ${Python3_EXECUTABLE} ${CMAKE_SOURCE_DIR}/tools/test_check_dead.py)
        set_tests_properties(test_check_dead PROPERTIES LABELS analysis RUN_SERIAL TRUE)
        # The diagram gate: tools/mermaid parses and renders every Mermaid block of the
        # tracked Markdown with the pinned Mermaid 13 (the CI lint job runs `npm ci` and
        # the check; locally install once with `npm ci` in tools/mermaid). Registered
        # where Node and that install exist.
        find_program(NODE_EXECUTABLE NAMES node)
        find_package(Git QUIET)
        if(NODE_EXECUTABLE AND Git_FOUND AND EXISTS "${CMAKE_SOURCE_DIR}/tools/mermaid/node_modules/mermaid/package.json")
            add_test(NAME test_mermaid
                     COMMAND ${NODE_EXECUTABLE} "${CMAKE_SOURCE_DIR}/tools/mermaid/check_mermaid.mjs" "${CMAKE_SOURCE_DIR}")
            set_tests_properties(test_mermaid PROPERTIES LABELS analysis RUN_SERIAL TRUE
                                 ENVIRONMENT "GIT=${GIT_EXECUTABLE}")
        endif()
        # The dead-code gate runs the vendored snapshot in family mode: a
        # header that only another repository includes is not dead, so the
        # gate needs the sibling checkouts next to this repository. A
        # checkout without siblings (a CI runner) skips the registration.
        get_filename_component(CHECK_DEAD_FAMILY "${CMAKE_SOURCE_DIR}" DIRECTORY)
        set(CHECK_DEAD_SIBLINGS "")
        file(GLOB _check_dead_entries LIST_DIRECTORIES true "${CHECK_DEAD_FAMILY}/*")
        foreach(_entry IN LISTS _check_dead_entries)
            get_filename_component(_entry_abs "${_entry}" ABSOLUTE)
            if(IS_DIRECTORY "${_entry_abs}" AND NOT _entry_abs STREQUAL CMAKE_SOURCE_DIR)
                list(APPEND CHECK_DEAD_SIBLINGS "${_entry_abs}")
            endif()
        endforeach()
        if(CHECK_DEAD_SIBLINGS)
            add_test(NAME test_dead
                     COMMAND ${Python3_EXECUTABLE} ${CMAKE_SOURCE_DIR}/tools/check_dead.py
                             --repo "${CMAKE_SOURCE_DIR}"
                             --family "${CMAKE_SOURCE_DIR}/..")
            set_tests_properties(test_dead PROPERTIES SKIP_RETURN_CODE 77 LABELS analysis RUN_SERIAL TRUE)
        endif()
    endif()
endif()

