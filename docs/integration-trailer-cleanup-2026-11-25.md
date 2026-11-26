# Limpieza de trailers de coautoría en `integration/tfg-2026-11-25` (25/11/2026)

Solo en esta rama (no publicada). `main`, `integration/multiagent-supervisor`, `integration/rover-isolated-demo` y
los repositorios de SafeFlight no se han tocado.

- Método: `git filter-branch --msg-filter` sobre `main..integration/tfg-2026-11-25`, eliminando únicamente la línea
  de coautoría de una herramienta de IA (23 commits). No había coautorías humanas.
- Estado anterior recuperable: rama `backup/tfg-2026-11-25-before-trailer-cleanup` (`08f71b8c2`).
- Comprobado para los 78 commits: mismo árbol, mismo autor y fecha de autoría, mismo committer y fecha, mismo
  asunto; el cuerpo solo difiere en el trailer eliminado. Árbol final idéntico. Quedan 0 trailers.
- 39 SHA cambian (los 23 con trailer y sus descendientes en esta rama); 39 quedan iguales.
- Referencias a SHA antiguos en archivos versionados (no se alteran; siguen resolviendo en las ramas originales):
  `docs/multiagent-supervisor.md` (`693d93846`), `docs/integration-merge-plan-2026-11-25.md` (`99ea43f6d`,
  `c88f7e26e`). Ninguna evidencia ni contrato depende de SHA de commit (los contratos fijan SHA-256 de archivos).
  Si las ramas originales se borran en el futuro, esas tres referencias deben traducirse con el mapa.

## Mapa SHA antiguo → nuevo (solo los que cambian)

| Antiguo | Nuevo | Asunto |
|---|---|---|
| `99ea43f6df0dd9744b468d6fec5915d943336336` | `bbb1fb994baa0b4f02443327257e18f7e2645b54` | Never change a requested QGC plan altitude silently |
| `c88f7e26ea9fd12b3b5fadb0685082239a6226ca` | `c708f0ac2c11b7bc5ad39fef924ab60b880aff69` | Refuse QGC plan format versions and sections the importer does not read |
| `39bae80a6d9e10859fc806d2f010541709a3ec73` | `5ef6e16efc668fc8ba0544f95c373f6f8ba0956e` | Add an experimental operating-area decision for the direct Hermes validation path |
| `7934cbf1ea3376a1ac6667bc8553af4efc7c8086` | `46bbea0ece3588345ac0e05f5dc7406b5a26f159` | Add the experimental tfg.obs.event/1 observability package (offline) |
| `3d2718c897fb6aa4437f18fa26ef3f3d0eceb449` | `c7f91daf33be7ceb0298964a90e676a8f2b36cf7` | Add an offline Opik evaluation adapter for tfg.obs attempts |
| `3bf67f7a3962a898b21efa6cf048e7ae728aa217` | `e9b2d21d4c7090d47a6ffe304f9885853a5e3ceb` | Add an instrumented offline end-to-end mission demo (13 cases) |
| `ec048d77843bb78129d5ffd3fb48dfe256368d64` | `50bd3abe77db27d292d4a22131c910b2eb4d2545` | Spatial validation contract v2 with an authorized-area registry |
| `bc3b1493969cc690d9511a260643a806cad5c86b` | `2af95401669277b44eae78e71b65232a3586fbcf` | Demo: outside-area case within the linear model and a separate ambiguous-reference case |
| `19fb7825c7892e4238e45d3f64d5454fbbe13150` | `6cbbff789bb53186e8b40b9490522130ab8d6057` | Add a reproducible UAVbook-method trajectory report for recorded SITL runs |
| `fc793ea1ca75226ba192275be39a78a4dc40e5ed` | `5c7386b2835907860aa7ea15d7ad7ecb2effa264` | Record agent timeouts as errors instead of letting them escape the mission run |
| `fc2ab0ee182ac2930cbbc2da51a53b6e23e47d8e` | `43292130daf6dd88a12f9bb8fcf214a68c63a0cd` | Add the offline card-to-rover chain with adversarial cases |
| `9275408fce5fd1eba01f19b99b79fee142fe4658` | `f2772678cf526fdc2e5ef65853ceaf00300c5c97` | Project gate verdicts as decisions instead of inconclusive events |
| `c1547a6cd2da06aafa0806108fc70b745926ed75` | `bcbf273b44f52453ecc3280ecd7823abdd4a6052` | Consolidate demo outcomes into one OTel/Opik report and prepare the Opik send |
| `cba4eab5f10ee2fdcc2fcc57bbef64eb96243ec4` | `4ed3c4687726511e12a7b90ddcf7ca9d3850631a` | Add a self-contained mission view of the H2 flight and the agent chain |
| `babd88b37b5ad8e823ec19d85e1e646e8f815c53` | `e6e6d347bf77c8d0dae64df457934260a34d7059` | Compare the restricted-tools contract across the TFG's tool mechanisms |
| `97334a2d66601d6bef31b2684c23d071817f4459` | `3e95234e4e5b0689030dcd255b8a70fedaf6e688` | Enforce a capability policy per agent role at the tool invocation point |
| `5c75d8f7f2e1d2e8d015124640d159bf6de89514` | `c3789c7201837300b7b985c5ff5a68ff76cdd6f0` | Define the camera observation contract and the gated rover hand-off |
| `e991a3e1a6602eb4e858c1394e962107cd1ca5d2` | `a46185ec6eaa7cb9f3bd1574810896e45f5d5310` | Keep each drone's LangGraph events when one attempt validates two missions |
| `0bcfd6d078cb3ca2138cd98cc85820ec8f6efb70` | `ab4b8a0f6f5569b0d3d76ccf6b0ac84ae533d533` | Run the offline supervisor sequence from mission to evaluation |
| `a406258ded2d03f5d6f46511d9b333a236f7c6b0` | `680a3d2aebfc171605b6191d5d15806751225d4d` | Add a dry-run-only Opik emitter for the offline evaluations |
| `e4fdfb8df443f142aee65b84c77d550492df28cc` | `4e6818a21dda9e1f2258740ac55088d5c9dd0b09` | Consolidate UAVbook metrics and prepare PlotJuggler and OpenMCT contracts |
| `de2a4d3e89b3b785d88de647f5a58a830cd6350f` | `ea3bdef0d334ce1d12068299d25f1d70645d34e9` | Add an interactive mission explorer for the supervisor meeting |
| `693d93846b621c6555ca61d17e20d16858a8f3ea` | `5428e978862b41acc59adaf9bc39989c6d9b3d63` | Refuse the isolation probe outside the namespace sandbox |
| `b891db285e842033c05df5b02adbd290d7e44b77` | `3365cc040b092b78eb1d7e8e6009e94507d33ec7` | feat: integrate multiagent mission supervisor |
| `e316ca8ea1e4962048ce025791de447da88bab9c` | `b5d177ffe1eb70bafbb7d1e9ccbac68b794e0c19` | feat: enable EETAC mission interpretation through Hermes MCP |
| `2e4a2ed795ae3274c254a01db8aa9b4cb44dc816` | `3d621f3cd0b8c38571c45a2ec78716dacae0ef82` | feat(supervisor): read rover one-metre and .plan route results |
| `e098a520cbf8892ea256438c0fc633bbfde94172` | `e524e7057b764e776feb67233f4de18f8b090d4a` | feat(supervisor): per-vehicle .plan dispatch with separate stages |
| `c0ea72cf4f0991f329f73d54ad11c1493d782f81` | `f515b71b061edb1a669ef7d61772c419e4733d66` | feat(providers): aida alias, capability probe and provider benchmark |
| `b72a04b8137d99d30b2dbb9c0a1e9f6a148717cc` | `b96cc822d1b257a1e5063d530ae0891607b72b37` | feat(supervisor): signed mission transfer bundle for a simulation host |
| `c6b709ec2e52564fd39bade032fc05a01959395f` | `3f86bb66374e6d8bdd247a9fcb652b4f6def552c` | feat(supervisor): automatic mission report in JSON and Markdown |
| `dd01cd1f1c1f55575322105b43f40ab2b670f344` | `fac114d0fa1bbd6a5a32ee627bb924a7ec8c3d1c` | feat(webapp): read-only mission viewer with recorded telemetry replay |
| `aefdbce1638e5981a8dcbbe5fc727d2ec33abe65` | `4fc58b4c824ec34b717e012b2aecbdcf67abd8a7` | docs: demonstration guide and rover PID/socket review |
| `c9412a2f94481d3350c0880a56c2816cae51640b` | `53d862e351464ce364f0b3dd43bd57236687d350` | feat(webapp): deep link to a replay instant and headless visual check |
| `e5626946d33fa111679a1d82d8f1d540e84d8b8c` | `4f67a7298214b3134279a98e25074dfd07747f79` | feat(supervisor): Gazebo rover demo scenario and operator-stated ground limits |
| `b9e4a2a61824fcc47315c79f85a021c3023c1cc2` | `bbdcd8b762761c1ec21602b81ff162c0b4dab0fb` | fix(supervisor): rover route accreditation after the completed Gazebo session |
| `b585b57d1d7dd185ceb80aded48dd7b845708db1` | `423763c0e59e3805da7ecf508143a4731129012c` | feat(webapp): open the mission report from the viewer and timer-based replay |
| `1192fe49866424a9676f538d653bed25aaa62fe4` | `4f2bd3936bdf1e076d9d16b487aa949eba48d7c3` | merge: multi-agent supervisor, providers, plan dispatch, reports and mission viewer |
| `530fe48b2d63086466cf348b9646de8be4f7f3d8` | `47dfe04e67d6eaf10031d5ed4ba00ec2f3affc35` | merge: isolated ArduRover demo controller, .plan route execution and evidence |
| `08f71b8c22239e5df9b57d42c0520a3e104e0c3f` | `878c42d424f973050c6df1320d85312cfa190ec5` | merge: rover branch updates (AI-generated plan evidence, stop observation test) |

## Consecuencia para nuevas integraciones

Tras la reescritura, los commits del supervisor tienen otro SHA en esta rama: volver a fusionar
`integration/multiagent-supervisor` genera conflictos add/add. Los commits nuevos del supervisor se traen con
`git cherry-pick` (como `39c0aba4b` → `731801b8b`). La rama del rover no se reescribió en su parte propia
posterior al 25/11 por la tarde y se sigue fusionando sin conflictos.
