# TB520FU macOS build

This repository targets the Lenovo TB520FU (Lapis, SM8650) only. The first stage builds an input device tree, validates the CPU, GIC, timer and PSCI bindings against the pinned UniXNU interface and exports Apple open-source XNU headers on a macOS runner.

The source lives on the [development branch](https://github.com/Xiaojie1337/tb520fu-macos-build/tree/exp/pl001-tb520fu-board-inputs). The manual workflow uses the standard macos-26 runner. The test for the ADT encoder uses synthetic RAM in a temporary directory. A hardware memory map is still required. No flashable image is produced.

The workflow handles only public source and sanitized build output. Keep proprietary firmware, operating system images, device identifiers and credentials out of this repository.
