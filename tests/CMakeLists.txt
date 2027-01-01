include(FetchContent)

find_package(GTest QUIET)
if(NOT GTest_FOUND)
    set(gtest_force_shared_crt ON CACHE BOOL "" FORCE)
    FetchContent_Declare(
        googletest
        GIT_REPOSITORY https://github.com/google/googletest.git
        GIT_TAG v1.15.2
        GIT_SHALLOW TRUE
    )
    FetchContent_MakeAvailable(googletest)
    # gtest v1.15.2 has an implicit char8_t->char32_t conversion in C++23;
    # suppress it - but only where the compiler actually KNOWS
    # -Wno-character-conversion. clang added that warning group after the
    # runner images' bundled clang; an unknown -Wno-* option is silent until
    # -Werror, where it hard-fails (observed in CI). The check runs with
    # -Werror so it fails exactly like the real build would - and a compiler
    # whose check fails also cannot emit the warning, so flag and warning
    # stay coupled (verified: clang-cl 22 warns AND knows the flag; the
    # runner's clang does neither).
    include(CheckCXXCompilerFlag)
    set(_aether_saved_required_flags "${CMAKE_REQUIRED_FLAGS}")
    set(CMAKE_REQUIRED_FLAGS "${CMAKE_REQUIRED_FLAGS} -Werror")
    check_cxx_compiler_flag("-Wno-character-conversion" AETHER_HAVE_WNO_CHARACTER_CONVERSION)
    set(CMAKE_REQUIRED_FLAGS "${_aether_saved_required_flags}")
    if(AETHER_HAVE_WNO_CHARACTER_CONVERSION)
        foreach(_gt_tgt IN ITEMS gtest gtest_main gmock gmock_main)
            if(TARGET ${_gt_tgt})
                target_compile_options(${_gt_tgt} PRIVATE
                    $<$<CXX_COMPILER_ID:Clang,MSVC>:-Wno-character-conversion>
                )
            endif()
        endforeach()
    endif()
endif()

if(TARGET gtest)
    set_property(TARGET gtest PROPERTY SYSTEM ON)
endif()
if(TARGET gtest_main)
    set_property(TARGET gtest_main PROPERTY SYSTEM ON)
endif()
if(NOT TARGET GTest::gtest AND TARGET gtest)
    add_library(GTest::gtest ALIAS gtest)
endif()
if(NOT TARGET GTest::gtest_main AND TARGET gtest_main)
    add_library(GTest::gtest_main ALIAS gtest_main)
endif()

add_executable(aether_tests
    test_blender_roundtrip.cpp
    test_material_library.cpp
    test_morphing.cpp
    test_obj_importer.cpp
    test_opacity_micromap.cpp
    test_scene_animator.cpp
    test_scene_parser.cpp
    test_skinning.cpp
)

target_link_libraries(aether_tests
    PRIVATE aether::aether aether_project_options tomlplusplus::tomlplusplus GTest::gtest GTest::gtest_main
)
# tomlplusplus: MaterialKwTables.hpp (included directly by the KwTablePairingInvariant
# test) exposes toml++ types; the PRIVATE link on aether does not propagate its
# interface include dirs, so the test target links the same imported target itself.

# Aether owns the canonical assets; tests parse real .scene / .mtlx fixtures.
target_compile_definitions(aether_tests
    PRIVATE AETHER_ASSETS_DIR="${AETHER_ASSETS_DIR}"
)

include(GoogleTest)
# Test discovery runs the fresh executable once (a cold DLL load or a virus scan on its first
# start); the 5 s default fails a build on a loaded machine.
gtest_discover_tests(aether_tests DISCOVERY_TIMEOUT 60)

# aether-validate through its real command line: the summary counts the
# analytic lights of an accepted scene, and a scene the format rejects exits 1
# (the message itself is pinned by the parser tests).
add_test(NAME test_validate_counts_lights
    COMMAND aether-validate "${CMAKE_CURRENT_SOURCE_DIR}/fixtures/lights.scene.toml")
set_tests_properties(test_validate_counts_lights PROPERTIES
    PASS_REGULAR_EXPRESSION "scene OK .*4 lights")

add_test(NAME test_validate_rejects_light_unit_mismatch
    COMMAND aether-validate "${CMAKE_CURRENT_SOURCE_DIR}/fixtures/lights_rejected.scene.toml")
set_tests_properties(test_validate_rejects_light_unit_mismatch PROPERTIES WILL_FAIL TRUE)
