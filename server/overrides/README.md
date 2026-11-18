# Overrides

YAML 列表，导入时写入 `app_overrides`，字段级覆盖自动解析结果（人工优先）。

```yaml
- key: google/chrome
  patch:
    download:
      type: landing
      signature_required: true
  note: 官方直链频繁变化，先保持落地页
```

导入方式：`server/app/seed_loader.py` 的 `load_seeds/apply_overrides`，由运维手册中的 compose 命令调用。
