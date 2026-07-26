package cn.iocoder.yudao.module.mdm.service.stationtag;

import cn.iocoder.yudao.module.mdm.controller.admin.stationtagvalue.vo.StationTagValueBatchSaveReqVO;
import cn.iocoder.yudao.module.mdm.controller.admin.stationtagvalue.vo.StationTagValueItemVO;

import jakarta.validation.Valid;
import java.util.List;

public interface StationTagValueService {

    List<StationTagValueItemVO> getTagValueListByStation(String stationCode);

    void batchSaveTagValues(@Valid StationTagValueBatchSaveReqVO reqVO);

}
