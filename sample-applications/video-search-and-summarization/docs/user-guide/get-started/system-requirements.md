# System Requirements

This page provides detailed hardware, software, and platform requirements to help you set up and run the application efficiently.

## Hardware Platforms Used for validation

- Intel® Xeon® processor: Fourth generation, fifth, and sixth generations.
- Intel® Arc™ B580 GPU with the following Intel® Xeon® processor configurations:
  - Intel® Xeon® Platinum processor 8490H
  - Intel® Xeon® Platinum processor 8468V
  - Intel® Xeon® Platinum processor 8580
- Intel® Arc™ A770 GPU with the following Intel® Core™ processor configurations:
  - Intel® Core™ Ultra 7 processor 265K
  - Intel® Core™ Ultra 9 processor 285K
- Intel® Core&trade; Ultra 2 and 3 with integrated GPU. It is possible to run smaller pipelines of VSS on these platforms. Model selection plays a key role in determining the performance achieved.

## Operating Systems Used for validation

- Ubuntu 24.04 LTS and Ubuntu 26.04 LTS.
- If a GPU is available, check the [Intel GPU hardware support table](https://dgpu-docs.intel.com/devices/hardware-table.html) for the kernel version required by your GPU.

## Minimum Configuration

The recommended minimum configuration for memory is 64 GB, and for storage is 128 GB. Further requirements is dependent on the specific configuration of the application like KV cache, context size, and etc. Any changes to the default parameters of the sample application must be assessed for memory and storage implications.

It is possible to reduce the memory to 32 GB, provided that the model configuration is also reduced. Raise an issue in the GitHub repository if you require support for smaller configurations.

## Software Requirements

See [deployment prerequisites](../get-started.md#prerequisites) for the tools
required by the Make targets and [build prerequisites](../build-from-source.md#prerequisites)
for local image builds.

## Compatibility Notes

**Known Limitations**:

- None

## Validation

- Ensure all dependencies are installed and configured before proceeding to [Get Started](../get-started.md).
