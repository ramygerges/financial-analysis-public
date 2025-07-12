# Version Management Guide

## Current Versions

### v1.0.0 - SQL-Only Financial Analysis System
- **Release Date**: Current
- **Status**: ✅ Released
- **Features**:
  - Complete SQL-based financial analysis system
  - Financial statement models (Balance Sheet, Income Statement, Cash Flow)
  - Financial metrics calculations
  - Discounted Cash Flow analysis
  - Exchange rate handling
  - Stock price data integration
  - Database population scripts

## Git Workflow

### Branch Strategy
- **`main`**: Production-ready code (currently v1.0.0)
- **`develop`**: Development branch for new features (web version)
- **Feature branches**: Create from `develop` for specific features

### Versioning Convention
We use [Semantic Versioning](https://semver.org/):
- **MAJOR.MINOR.PATCH**
  - MAJOR: Breaking changes
  - MINOR: New features, backward compatible
  - PATCH: Bug fixes, backward compatible

### Release Process
1. **Create Release Tag**:
   ```bash
   git tag -a v1.0.0 -m "Release v1.0.0: Description"
   git push origin v1.0.0
   ```

2. **Create GitHub Release**:
   - Go to GitHub repository
   - Click "Releases" → "Create a new release"
   - Select the tag
   - Add release notes

3. **Development Workflow**:
   ```bash
   # Start new feature
   git checkout develop
   git checkout -b feature/web-interface

   # Work on feature...

   # Merge back to develop
   git checkout develop
   git merge feature/web-interface
   git push origin develop
   ```

## Upcoming Versions

### v2.0.0 - Web Interface (Planned)
- **Target**: Web-based user interface
- **Branch**: `develop`
- **Status**: 🚧 In Development

### v1.1.0 - SQL Enhancements (Future)
- **Target**: Additional SQL features and optimizations
- **Branch**: `main` (after web version is complete)
- **Status**: 📋 Planned

## Rollback Instructions

To rollback to v1.0.0:
```bash
git checkout v1.0.0
git checkout -b rollback-v1.0.0
git push origin rollback-v1.0.0
```

## Notes
- Always create feature branches from `develop`
- Merge to `main` only for releases
- Tag releases immediately after merging to `main`
- Keep `develop` branch stable for integration testing
