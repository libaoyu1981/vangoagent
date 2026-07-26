package cn.iocoder.yudao.module.mdm.convert.paymethod;

import cn.iocoder.yudao.framework.common.pojo.PageResult;
import cn.iocoder.yudao.module.mdm.controller.admin.paymethod.vo.PayMethodRespVO;
import cn.iocoder.yudao.module.mdm.controller.admin.paymethod.vo.PayMethodSaveReqVO;
import cn.iocoder.yudao.module.mdm.controller.admin.paymethod.vo.PayMethodSimpleRespVO;
import cn.iocoder.yudao.module.mdm.dal.dataobject.paymethod.PayMethodDO;
import org.mapstruct.Mapper;
import org.mapstruct.factory.Mappers;

import java.util.List;

@Mapper
public interface PayMethodConvert {

    PayMethodConvert INSTANCE = Mappers.getMapper(PayMethodConvert.class);

    PayMethodDO convert(PayMethodSaveReqVO bean);

    PayMethodRespVO convert(PayMethodDO bean);

    List<PayMethodRespVO> convertList(List<PayMethodDO> list);

    PageResult<PayMethodRespVO> convertPage(PageResult<PayMethodDO> page);

    PayMethodSimpleRespVO convertSimple(PayMethodDO bean);

    List<PayMethodSimpleRespVO> convertSimpleList(List<PayMethodDO> list);

}
