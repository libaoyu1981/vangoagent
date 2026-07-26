package cn.iocoder.yudao.module.mdm.controller.admin.stationtagvalue;

import cn.iocoder.yudao.framework.common.pojo.CommonResult;
import cn.iocoder.yudao.module.mdm.controller.admin.stationtagvalue.vo.StationTagValueBatchSaveReqVO;
import cn.iocoder.yudao.module.mdm.controller.admin.stationtagvalue.vo.StationTagValueItemVO;
import cn.iocoder.yudao.module.mdm.service.stationtag.StationTagValueService;
import io.swagger.v3.oas.annotations.Operation;
import io.swagger.v3.oas.annotations.Parameter;
import io.swagger.v3.oas.annotations.tags.Tag;
import jakarta.annotation.Resource;
import jakarta.validation.Valid;
import org.springframework.security.access.prepost.PreAuthorize;
import org.springframework.validation.annotation.Validated;
import org.springframework.web.bind.annotation.*;

import java.util.List;

import static cn.iocoder.yudao.framework.common.pojo.CommonResult.success;

@Tag(name = "管理后台 - 油站标签值")
@RestController
@RequestMapping("/mdm/station-tag-value")
@Validated
public class StationTagValueController {

    @Resource
    private StationTagValueService stationTagValueService;

    @GetMapping("/list-by-station")
    @Operation(summary = "获得油站标签值列表")
    @Parameter(name = "stationCode", description = "油站编码", required = true)
    @PreAuthorize("@ss.hasPermission('mdm:station-tag-value:query')")
    public CommonResult<List<StationTagValueItemVO>> getTagValueListByStation(
            @RequestParam("stationCode") String stationCode) {
        return success(stationTagValueService.getTagValueListByStation(stationCode));
    }

    @PostMapping("/batch-save")
    @Operation(summary = "批量保存油站标签值")
    @PreAuthorize("@ss.hasPermission('mdm:station-tag-value:update')")
    public CommonResult<Boolean> batchSaveTagValues(@Valid @RequestBody StationTagValueBatchSaveReqVO reqVO) {
        stationTagValueService.batchSaveTagValues(reqVO);
        return success(true);
    }

}
