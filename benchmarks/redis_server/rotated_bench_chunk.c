#include "chunk.h"
#include "rmutil/alloc.h"

#ifdef RLS_BENCH_DIAGNOSTICS
#include "benchmark_diagnostics.h"
#include <stdio.h>
#include <time.h>
#endif

void *rls_new(size_t bytes);
void rls_free(void *raw);
size_t rls_count(const void *raw);
size_t rls_bytes(const void *raw, bool include_struct);
uint64_t rls_first(const void *raw);
uint64_t rls_last(const void *raw);
double rls_last_value(const void *raw);
bool rls_find(const void *raw, uint64_t time, double *value);
bool rls_append(void *raw, uint64_t time, double value);
void rls_upsert(void *raw, uint64_t time, double value, bool replace);
size_t rls_range(const void *raw, uint64_t start, uint64_t end, uint64_t *timestamps,
                 double *values, size_t stride, bool reverse);
size_t rls_delete_range(void *raw, uint64_t start, uint64_t end);
void *rls_clone(const void *raw);
void *rls_split(void *raw);
void rls_replay_stats(size_t *growths, size_t *splits);

void rls_bench_info(RedisModuleInfoCtx *ctx, int crash_report) {
    if (crash_report) return;
    size_t growths, splits;
    rls_replay_stats(&growths, &splits);
    RedisModule_InfoAddSection(ctx, "chunk_replay");
    RedisModule_InfoAddFieldULongLong(ctx, "buffer_growths", growths);
    RedisModule_InfoAddFieldULongLong(ctx, "chunk_splits", splits);
#ifdef RLS_BENCH_DIAGNOSTICS
    const RlsDiagnostics *stats = rls_diagnostics();
#define RLS_REPORT_FIELD(name) RedisModule_InfoAddFieldULongLong(ctx, #name, stats->name);
    RLS_DIAGNOSTIC_FIELDS(RLS_REPORT_FIELD)
#undef RLS_REPORT_FIELD
    char field[32];
    for (int i = 0; i < RLS_DEPTH_BINS; ++i) {
        snprintf(field, sizeof(field), "depth_bin_%d", i);
        RedisModule_InfoAddFieldULongLong(ctx, field, stats->depth_hist[i]);
    }
    for (int i = 0; i < RLS_OCCUPANCY_BINS; ++i) {
        snprintf(field, sizeof(field), "occupancy_bin_%d", i);
        RedisModule_InfoAddFieldULongLong(ctx, field, stats->occupancy_hist[i]);
    }
#endif
}

static int rls_defrag(RedisModuleDefragCtx *ctx, void *data, unsigned char *key,
                      size_t keylen, void **newptr) {
    (void)ctx;
    (void)data;
    (void)key;
    (void)keylen;
    (void)newptr;
    return DefragStatus_Finished;
}

static ChunkResult rls_add_sample(Chunk_t *chunk, Sample *sample) {
    return rls_append(chunk, sample->timestamp, sample->value) ? CR_OK : CR_END;
}

static ChunkResult rls_upsert_sample(UpsertCtx *ctx, int *size, DuplicatePolicy policy) {
    Sample old = { .timestamp = ctx->sample.timestamp };
    bool found = rls_find(ctx->inChunk, ctx->sample.timestamp, &old.value);
    *size = 0;
    if (found && handleDuplicateSample(policy, old, &ctx->sample) != CR_OK) return CR_ERR;
    rls_upsert(ctx->inChunk, ctx->sample.timestamp, ctx->sample.value, found);
    *size = found ? 0 : 1;
    return CR_OK;
}

static void rls_process(const Chunk_t *chunk, uint64_t start, uint64_t end,
                        EnrichedChunk *out, bool reverse) {
    ResetEnrichedChunk(out);
    if (!chunk) return;
    out->samples.num_samples = rls_range(chunk, start, end, out->samples.timestamps,
                                         out->samples._values, out->samples.values_per_sample, reverse);
    out->rev = reverse;
}

#ifdef RLS_BENCH_DIAGNOSTICS
void rls_range_resize_scratch(Samples *samples, size_t count) {
    struct timespec start, end;
    clock_gettime(CLOCK_MONOTONIC, &start);
    ReallocSamplesArray(samples, count);
    clock_gettime(CLOCK_MONOTONIC, &end);
    const uint64_t ns = (end.tv_sec - start.tv_sec) * UINT64_C(1000000000) + end.tv_nsec - start.tv_nsec;
    const size_t bytes = count * (sizeof(timestamp_t) + samples->values_per_sample * sizeof(double));
    rls_observe_range_scratch(bytes, ns);
}
#endif

static uint64_t rls_samples(Chunk_t *chunk) { return rls_count(chunk); }
static uint64_t rls_start(Chunk_t *chunk) { return rls_first(chunk); }
static uint64_t rls_end(Chunk_t *chunk) { return rls_last(chunk); }
static double rls_end_value(Chunk_t *chunk) { return rls_last_value(chunk); }

static Chunk *rls_materialize(Chunk_t *value) {
    size_t count = rls_count(value);
    Chunk *packed = Uncompressed_NewChunk((count * sizeof(Sample) > rls_bytes(value, false))
                                             ? count * sizeof(Sample) : rls_bytes(value, false));
    if (count == 0) return packed;
    uint64_t *timestamps = malloc(count * sizeof(uint64_t));
    double *values = malloc(count * sizeof(double));
    rls_range(value, 0, UINT64_MAX, timestamps, values, 1, false);
    for (size_t i = 0; i < count; ++i) {
        Sample item = { .timestamp = timestamps[i], .value = values[i] };
        Uncompressed_AddSample(packed, &item);
    }
    free(timestamps);
    free(values);
    return packed;
}

static void rls_save_rdb(Chunk_t *chunk, struct RedisModuleIO *io) {
    Chunk *packed = rls_materialize(chunk);
    Uncompressed_SaveToRDB(packed, io);
    Uncompressed_FreeChunk(packed);
}

static Chunk_t *rls_restore_packed(Chunk *packed) {
    Chunk_t *result = rls_new(packed->size);
    for (size_t i = 0; i < packed->num_samples; ++i) {
        const Sample sample = packed->samples[i];
        rls_upsert(result, sample.timestamp, sample.value, false);
    }
    Uncompressed_FreeChunk(packed);
    return result;
}

static int rls_load_rdb(Chunk_t **chunk, struct RedisModuleIO *io) {
    Chunk_t *packed = NULL;
    int stat = Uncompressed_LoadFromRDB(&packed, io);
    *chunk = stat == TSDB_OK ? rls_restore_packed(packed) : NULL;
    return stat;
}

static void rls_mr_save(Chunk_t *chunk, WriteSerializationCtx *ctx) {
    Chunk *packed = rls_materialize(chunk);
    Uncompressed_MRSerialize(packed, ctx);
    Uncompressed_FreeChunk(packed);
}

static int rls_mr_load(Chunk_t **chunk, ReaderSerializationCtx *ctx) {
    Chunk_t *packed = NULL;
    int stat = Uncompressed_MRDeserialize(&packed, ctx);
    *chunk = stat == TSDB_OK ? rls_restore_packed(packed) : NULL;
    return stat;
}

const ChunkFuncs rotatedBenchChunk = {
    .NewChunk = rls_new,
    .FreeChunk = rls_free,
    .CloneChunk = rls_clone,
    .SplitChunk = rls_split,
    .DefragChunk = rls_defrag,
    .DelRange = rls_delete_range,
    .AddSample = rls_add_sample,
    .UpsertSample = rls_upsert_sample,
    .ProcessChunk = rls_process,
    .GetChunkSize = rls_bytes,
    .GetNumOfSample = rls_samples,
    .GetLastTimestamp = rls_end,
    .GetLastValue = rls_end_value,
    .GetFirstTimestamp = rls_start,
    .SaveToRDB = rls_save_rdb,
    .LoadFromRDB = rls_load_rdb,
    .MRSerialize = rls_mr_save,
    .MRDeserialize = rls_mr_load,
};
