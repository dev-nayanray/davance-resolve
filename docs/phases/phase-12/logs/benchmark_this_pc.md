# Benchmark: Windows 11 (2026-12-23T14:59:26+00:00)

- Processor: AMD64 Family 25 Model 97 Stepping 2, AuthenticAMD, 8 cores / 16 threads, 3801 MHz
- Memory: 16.2 GB, 3.48 GB free at the start
- Disk: 47.7 GB free of 453.8 GB (10.5 %)
- ffmpeg version 8.1.1-full_build-www.gyan.dev Copyright (c) 2000-2026 the FFmpeg developers; Python 3.12.8

| Measurement | Result | Time | Peak memory |
|---|---|---|---|
| Render 1080p, ultrafast, threads ffmpeg's choice | 15.72 x real time | 0.636 s | 453.0 MB |
| Render 1080p, ultrafast, threads 2 | 10.89 x real time | 0.918 s | 201.6 MB |
| Render 1080p, medium, threads ffmpeg's choice | 6.3 x real time | 1.588 s | 1063.4 MB |
| Proxy (720p) | 12.45 x real time | 0.803 s | 501.7 MB |
| Photo export, 24 MP | 1.29 s per photo | 3.871 s | 962.1 MB |
| Disk | write 1040.7 MB/s, read 4665.9 MB/s (cached) | 0.246 s | 0.1 MB |
| Database query | median 0.103 ms, p95 0.171 ms | 0.306 s | 25.7 MB |

Step times from the database (succeeded attempts):

| Step | Runs | Median | Max |
|---|---|---|---|
| RENDER | 25 | 3.4 s | 237.72 s |
| AUDIO | 36 | 3.02 s | 100.36 s |
| MEDIA_SCAN | 56 | 2.73 s | 21.95 s |
| FOOTAGE_ANALYSIS | 51 | 2.36 s | 16.05 s |
| POST_RENDER_QC | 24 | 2.1 s | 12.28 s |
| PHOTO_INTAKE | 13 | 1.21 s | 2.84 s |
| PHOTO_EXPORT | 12 | 1.15 s | 1.37 s |
| FINAL_DELIVERY | 11 | 1.08 s | 1.75 s |
| PHOTO_DESIGN | 7 | 1.06 s | 1.77 s |
| SOCIAL_PUBLISHING_PACKAGE | 16 | 0.89 s | 2.54 s |
| PHOTO_COLOR | 7 | 0.47 s | 1.43 s |
| COLOR | 44 | 0.44 s | 4.71 s |
| PHOTO_QC | 12 | 0.42 s | 0.7 s |
| PHOTO_COMPOSITE | 7 | 0.14 s | 0.17 s |
| THUMBNAIL | 14 | 0.13 s | 4.71 s |

## Advice

No hardware advice: this run is not on the production machine. Run it on the Mac mini with --production-machine "Mac mini" to compare with the targets.
