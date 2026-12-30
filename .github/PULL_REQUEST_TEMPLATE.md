## Summary

## Tests
- [ ] Tests first (failing test committed before implementation)

## Definition of Done
- [ ] Python changes keep >=80% line+branch coverage (or staged milestone documented)
- [ ] Kernel changes add >=1 selftest case + >=1 integration test
- [ ] `make static` green
- [ ] `make verify` green locally and CI (TCG)
- [ ] Hygiene green (no tracked generated artifacts)
- [ ] Docs updated (README/DEVELOPMENT/ABI as needed)
- [ ] Security review for syscall/memory/ELF changes
- [ ] No >10% boot-time regression vs bench/baseline.json (or baseline updated with justification)
- [ ] Rollback command stated (`git revert <sha>` + `make clean`)
