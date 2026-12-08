#pragma once

#include <stdint.h>

#define RLS_DEPTH_BINS 9
#define RLS_OCCUPANCY_BINS 11

#define RLS_DIAGNOSTIC_FIELDS(X) \
    X(insert_count) X(historical_insert_count) X(depth_sum) X(occupancy_ppm_sum) \
    X(insert_record_bytes) X(insert_slot_bytes) X(growth_copy_bytes) X(growth_vector_reallocs) \
    X(growth_ns) X(new_chunk_count) X(new_chunk_ns) X(split_copy_bytes) X(split_ns) \
    X(range_chunks) X(range_rows) X(range_spans) X(range_lookup_ns) X(range_materialize_ns) \
    X(range_scratch_grows) X(range_scratch_requested_bytes) X(range_scratch_ns)

typedef struct {
#define RLS_DECLARE_FIELD(name) uint64_t name;
    RLS_DIAGNOSTIC_FIELDS(RLS_DECLARE_FIELD)
#undef RLS_DECLARE_FIELD
    uint64_t depth_hist[RLS_DEPTH_BINS];
    uint64_t occupancy_hist[RLS_OCCUPANCY_BINS];
} RlsDiagnostics;

#ifdef __cplusplus
extern "C" {
#endif
const RlsDiagnostics *rls_diagnostics(void);
void rls_observe_range_scratch(uint64_t bytes, uint64_t ns);
#ifdef __cplusplus
}
#endif
