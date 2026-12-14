#include <stdio.h>
#include <stdlib.h>
#include <stdint.h>
#include <string.h>
#include <math.h>
#ifdef USE_MBELIB_NEO
#include <mbelib-neo/mbelib.h>
#else
#include <mbelib.h>
#endif

static const int rW[36] = {0,1,0,1,0,1,0,1,0,1,0,1,0,1,0,1,0,1,0,1,0,1,0,2,0,2,0,2,0,2,0,2,0,2,0,2};
static const int rX[36] = {23,10,22,9,21,8,20,7,19,6,18,5,17,4,16,3,15,2,14,1,13,0,12,10,11,9,10,8,9,7,8,6,7,5,6,4};
static const int rY[36] = {0,2,0,2,0,2,0,2,0,3,0,3,1,3,1,3,1,3,1,3,1,3,1,3,1,3,1,3,1,3,1,3,1,3,1,3};
static const int rZ[36] = {5,3,4,2,3,1,2,0,1,13,0,12,22,11,21,10,20,9,19,8,18,7,17,6,16,5,15,4,14,3,13,2,12,1,11,0};

static void le16(FILE *f, uint16_t v){ fputc(v&255,f); fputc((v>>8)&255,f); }
static void le32(FILE *f, uint32_t v){ fputc(v&255,f); fputc((v>>8)&255,f); fputc((v>>16)&255,f); fputc((v>>24)&255,f); }

static void wav_header(FILE *f, int samples, int rate){
    uint32_t data = samples*2;
    fwrite("RIFF",1,4,f); le32(f,36+data); fwrite("WAVEfmt ",1,8,f); le32(f,16);
    le16(f,1); le16(f,1); le32(f,rate); le32(f,rate*2); le16(f,2); le16(f,16);
    fwrite("data",1,4,f); le32(f,data);
}

static void fill_frame(char fr[4][24], const uint8_t *dibits, int *idx, int start, int count){
    for(int i=start; i<start+count && *idx<132; i++){
        uint8_t d = dibits[(*idx)++];
        fr[rW[i]][rX[i]] = (d >> 1) & 1;
        fr[rY[i]][rZ[i]] = d & 1;
    }
}

static int decode_frame(char frame[4][24], float *pcm, mbe_parms *cur,
                        mbe_parms *prev, mbe_parms *enh) {
    char bits[49] = {0};
#ifdef USE_MBELIB_NEO
    return mbe_processAmbe3600x2450Framef(pcm, NULL, frame, bits, cur, prev, enh);
#else
    int errors = 0, total = 0;
    char status[64] = {0};
    mbe_processAmbe3600x2450Framef(pcm, &errors, &total, status, frame, bits,
                                   cur, prev, enh, 3);
    return total;
#endif
}

static int convert(FILE *in, long count, float *pcm, const char *path) {
    mbe_parms cur = {0}, prev = {0}, enh = {0};
    mbe_initMbeParms(&cur, &prev, &enh);
    long errors = 0;
    float peak = 1.0f;
    for (long n = 0; n < count; ++n) {
        uint8_t bytes[33], dibits[132];
        if (fread(bytes, 1, sizeof bytes, in) != sizeof bytes) return 1;
        for (int i = 0; i < 132; ++i)
            dibits[i] = (bytes[i / 4] >> (6 - 2 * (i % 4))) & 3;
        char frames[3][4][24] = {0};
        int idx = 0;
        fill_frame(frames[0], dibits, &idx, 0, 36);
        fill_frame(frames[1], dibits, &idx, 0, 18);
        idx += 24;  /* sync or embedded signalling */
        fill_frame(frames[1], dibits, &idx, 18, 18);
        fill_frame(frames[2], dibits, &idx, 0, 36);
        for (int i = 0; i < 3; ++i) {
            float *audio = pcm + n * 480 + i * 160;
            int rc = decode_frame(frames[i], audio, &cur, &prev, &enh);
            if (rc < 0) return 1;
            errors += rc;
            for (int j = 0; j < 160; ++j) {
                if (!isfinite(audio[j])) return 1;
                peak = fmaxf(peak, fabsf(audio[j]));
            }
        }
    }
    /* One gain for the entire transmission, with headroom for MP3 resampling. */
    const float gain = 28000.0f / peak;
    FILE *out = fopen(path, "wb");
    if (!out) { perror("open output"); return 1; }
    wav_header(out, count * 480, 8000);
    for (long i = 0; i < count * 480; ++i)
        le16(out, (uint16_t)(int16_t)lrintf(pcm[i] * gain));
    int failed = ferror(out);
    if (fclose(out) || failed) return 1;
    fprintf(stderr, "decoded payloads=%ld seconds=%.2f errors=%ld\n",
            count, count * 0.06, errors);
    return 0;
}

int main(int argc, char **argv) {
    if (argc != 3) {
        fprintf(stderr, "usage: %s input.ambe33 output.wav\n", argv[0]);
        return 2;
    }
    FILE *in = fopen(argv[1], "rb");
    if (!in) { perror("open input"); return 1; }
    long len = fseek(in, 0, SEEK_END) == 0 ? ftell(in) : -1;
    if (len <= 0 || len % 33 || len / 33 > (UINT32_MAX - 36) / 960 ||
        (size_t)(len / 33) > SIZE_MAX / 480 / sizeof(float)) {
        fprintf(stderr, "invalid AMBE33 length\n");
        fclose(in);
        return 1;
    }
    rewind(in);
    long count = len / 33;
    float *pcm = calloc((size_t)count * 480, sizeof(float));
    int rc = pcm ? convert(in, count, pcm, argv[2]) : 1;
    free(pcm);
    fclose(in);
    return rc;
}
