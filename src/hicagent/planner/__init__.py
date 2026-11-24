"""The planner: `compiler._compile_query` as a driver over stage functions that share one `Plan`.

Stage modules import the helpers they use from `hicagent.compiler` inside their functions, so nothing here is
imported by `compiler` before `compiler` is complete."""
