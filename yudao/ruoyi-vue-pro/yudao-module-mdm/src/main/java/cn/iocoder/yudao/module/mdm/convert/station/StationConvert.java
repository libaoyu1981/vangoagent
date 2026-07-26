package cn.iocoder.yudao.module.mdm.convert.station;

import cn.iocoder.yudao.framework.common.pojo.PageResult;
import cn.iocoder.yudao.module.mdm.controller.admin.station.vo.StationRespVO;
import cn.iocoder.yudao.module.mdm.controller.admin.station.vo.StationSaveReqVO;
import cn.iocoder.yudao.module.mdm.controller.admin.station.vo.StationSimpleRespVO;
import cn.iocoder.yudao.module.mdm.dal.dataobject.station.StationDO;
import org.mapstruct.Mapper;
import org.mapstruct.factory.Mappers;

import java.util.List;

@Mapper
public interface StationConvert {

    StationConvert INSTANCE = Mappers.getMapper(StationConvert.class);

    StationDO convert(StationSaveReqVO bean);

    StationRespVO convert(StationDO bean);

    List<StationRespVO> convertList(List<StationDO> list);

    PageResult<StationRespVO> convertPage(PageResult<StationDO> page);

    StationSimpleRespVO convertSimple(StationDO bean);

    List<StationSimpleRespVO> convertSimpleList(List<StationDO> list);

}
